"""I4: the ai_reservation family runtime."""

from datetime import datetime, timedelta

import pytest

from app import ai_audit
from app import billing_runtime_ai as rt
from app.ai_providers import anthropic as anthropic_provider
from app.ai_providers import observer
from tests.test_ai_provider_observer import KW, FakeClient
from tests.test_billing_cutover import _org, _user


class FakeContext:
    """The worker's DeliveryContext surface the recorder uses."""

    def __init__(self, refuse_at=None):
        self.attempts, self.checks, self.records, self.refuse_at = 0, [], [], refuse_at

    def begin_attempt(self):
        self.attempts += 1
        return self.attempts

    def check_call(self, **kwargs):
        if self.refuse_at is not None and len(self.checks) == self.refuse_at:
            raise RuntimeError("runaway bound reached")
        self.checks.append(kwargs)

    def record_call(self, **kwargs):
        self.records.append(kwargs)

    def now(self):
        return datetime(2026, 11, 26, 12, 0)


def test_the_recorder_checks_before_and_records_after_every_request():
    ctx = FakeContext()
    recorder = rt.Phase12CallRecorder(ctx)
    with observer.observing(recorder):
        anthropic_provider.message_create(FakeClient(failures={"m1"}), candidates=["m1", "m2"], **KW)  # fallback
        anthropic_provider.message_create(FakeClient(), candidates=["m2"], **KW)  # the next tool round
    assert [(c["attempt_number"], c["call_index"], c["model"]) for c in ctx.checks] == [
        (1, 0, "m1"), (2, 0, "m2"), (2, 1, "m2")]
    assert [(r["component"], r["outcome"], r["usage_label"], r["input_tokens"]) for r in ctx.records] == [
        ("primary", "failed", "unknown", None), ("fallback", "succeeded", "reported", 11),
        ("tool_iteration", "succeeded", "reported", 11)]
    assert ctx.records[0]["error_category"] == "RuntimeError" and ctx.records[1]["error_category"] is None
    assert recorder.delivered_attempt == 2
    assert all(c["max_input_tokens"] >= rt.input_token_bound(1) and c["max_output_tokens"] == 500
               for c in ctx.checks)


def test_a_refused_check_sends_nothing_and_records_nothing():
    ctx, client = FakeContext(refuse_at=0), FakeClient()
    with observer.observing(rt.Phase12CallRecorder(ctx)), pytest.raises(RuntimeError, match="runaway"):
        anthropic_provider.message_create(client, candidates=["m1"], **KW)
    assert client.sent == [] and ctx.records == []


def test_the_input_bound_is_conservative_and_deterministic():
    assert rt.input_token_bound(0) == 1
    assert rt.input_token_bound(4000) == 2000  # four characters per token in practice: twice the real count


def test_a_modern_claim_is_never_stale_p4_0_evidence(db):
    """D-2: whatever its age, a Phase 12 operation stays in flight for the X1 classifier."""
    session = db.session
    owner = _user(session)
    org = _org(session, owner)
    operation = rt.claim_modern_operation(session, user_id=owner.id, organization_id=org.id,
                                          operation_type="conversation", thread_id="t1", route="continue",
                                          streaming=False)
    lifecycle = operation.metadata_json["turn_lifecycle"]
    assert lifecycle["version"] == ai_audit.MODERN_TURN_LIFECYCLE_VERSION != ai_audit.TURN_LIFECYCLE_VERSION
    later = datetime.utcnow() + timedelta(days=30)
    result = ai_audit.classify_unclosed_operation(operation, now=later, max_turn_seconds=60)
    assert (result["class"], result["in_flight"], result["reason"]) == (
        ai_audit.UNCLOSED_OUTSTANDING, True, "phase12_operation")
    session.rollback()


@pytest.mark.parametrize(("runaway_seconds", "wait_seconds"), [(150, 165), (600, 165), (30, 45)])
def test_modern_operation_wait_stays_below_staging_request_timeout(runaway_seconds, wait_seconds):
    from unittest.mock import Mock

    session = Mock()
    session.execute.return_value.scalar_one_or_none.return_value = {
        "runaway": {"max_operation_seconds": runaway_seconds}
    }
    assert rt.operation_timeout_seconds(session) == wait_seconds


def test_a_refused_request_never_runs_the_callers_save(db, monkeypatch):
    """The caller's save of the request runs only after authorization: a refused request saves nothing."""
    from app.billing_cutover import ModernContext
    from app import billing_ai_operations as ops

    session = db.session
    owner = _user(session)
    org = _org(session, owner)
    session.commit()
    saves = []

    class Refused:
        outcome, required_credits, available_credits = "credit_exhausted", 25_200, 10_000

    monkeypatch.setattr(ops, "authorize_ai_operation", lambda *_a, **_k: Refused())
    monkeypatch.setattr(rt, "configured_candidates", lambda *_a, **_k: [("anthropic", "claude-haiku-4-5")])
    with pytest.raises(rt.ModernOperationRefused):
        rt.submit_modern_operation(
            session, context=ModernContext(org.id, "unused"), user_id=owner.id, operation_type="conversation",
            generate=None, max_output_tokens=500, config={}, provider_timeout_seconds=60,
            idempotency_key="refused-request", request_fingerprint="original",
            before_authorize=lambda: saves.append("saved"),
        )
    assert saves == []


def test_work_organization_uses_the_callers_canonical_project(db):
    from app.models import UserSession

    session = db.session
    actor = _user(session)
    other = _user(session)
    work_org = _org(session, actor, members=(other,))
    unrelated = _org(session, other)
    actor.active_organization_id = work_org.id
    session.add_all([
        UserSession(user_id=actor.id, organization_id=work_org.id, session_id="duplicate", payload={}),
        UserSession(user_id=other.id, organization_id=unrelated.id, session_id="duplicate", payload={}),
        UserSession(user_id=other.id, organization_id=unrelated.id, session_id="unrelated", payload={}),
    ])
    session.commit()

    assert rt.operation_organization_id(session, actor, "duplicate") == work_org.id
    assert rt.operation_organization_id(session, actor, "unrelated") == work_org.id

    from app.session_access import worker_organization_scope

    with worker_organization_scope(other.id, work_org.id):
        # A worker keeps the organization it obtained before running, even if
        # the same actor's active organization and same-id project differ.
        assert rt.operation_organization_id(session, other, "duplicate") == work_org.id
        assert rt.operation_organization_id(session, other) == work_org.id
    assert rt.operation_organization_id(session, other, "duplicate") == unrelated.id


# ---------------------------------------------------------------------------
# The first hold is priced at the model the work routes to
# ---------------------------------------------------------------------------

CANDIDATES = [("anthropic", "claude-haiku-4-5"), ("anthropic", "claude-opus-4-8"),
              ("anthropic", "claude-sonnet-5"), ("google", "gemini-pro-test")]


@pytest.mark.parametrize("provider,model,expected", [
    ("anthropic", "claude-sonnet-5", ("anthropic", "claude-sonnet-5")),
    ("gemini", "gemini-pro-test", ("google", "gemini-pro-test")),  # routes say gemini; pricing says google
    ("anthropic", "claude-unpriced", None),
    (None, None, None),
])
def test_a_route_names_its_priced_candidate(provider, model, expected):
    assert rt.reservation_candidate(CANDIDATES, provider, model) == expected


@pytest.mark.parametrize("model_type,model", [
    ("pluto", "claude-haiku-4-5"), ("orbit", "claude-sonnet-5"), ("titan", "claude-opus-4-8"),
])
@pytest.mark.parametrize("api_key", [None, "test-key-not-real"])
def test_a_governed_operation_reserves_at_its_model_type(app, monkeypatch, model_type, model, api_key):
    """Under legacy (shadow) routing an operation runs its model type's model, and its hold is priced there. The
    hold comes from the call's own governed route plan, so with no usable provider key there is no route to
    price: the hold falls back to the costliest configured model (fail safe), as it does for any unknown."""
    from app.routes.ai_agent import _operation_reservation_route

    monkeypatch.setitem(app.config, "JASPEN_AI_ROUTER_MODE", "shadow")
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", api_key)
    with app.test_request_context():
        expected = ("anthropic", model) if api_key else None
        assert _operation_reservation_route(model_type, "score_next") == expected


def test_a_conversation_reserves_at_the_route_its_reply_uses(app, monkeypatch):
    from app.routes import ai_agent

    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "test-key-not-real")
    with app.test_request_context():
        for model_type, model in (("orbit", "claude-sonnet-5"), ("titan", "claude-opus-4-8")):
            selection = {"model_type": model_type, "llm_model": model}
            plan = ai_agent._conversation_route_plan("Should we bid?", [], selection)
            assert ai_agent._conversation_reservation_model("Should we bid?", [], selection) == (
                plan["routes"][0]["provider"], plan["routes"][0]["model"]) == ("anthropic", model)
        attached = ai_agent._conversation_reservation_model(
            "Read this", [], {"model_type": "orbit", "llm_model": "claude-sonnet-5"}, attachments=[{"name": "a"}])
        assert attached == ("anthropic", "claude-sonnet-5")

        def broken(*_a, **_k):
            raise RuntimeError("routing unavailable")

        monkeypatch.setattr(ai_agent, "_conversation_route_plan", broken)
        # Unknown: the reservation falls back to the costliest candidate; the turn is never failed here.
        assert ai_agent._conversation_reservation_model("Hi", [], {"model_type": "orbit"}) is None


def test_the_insufficient_credit_answer_distinguishes_an_empty_balance(app, db):
    from app.routes.ai_agent import _insufficient_credits_payload

    user = _user(db.session)
    db.session.commit()
    with app.test_request_context():
        short = _insufficient_credits_payload(user, 75_600, available_credits=50_000)
        empty = _insufficient_credits_payload(user, 75_600, available_credits=0)
        unknown = _insufficient_credits_payload(user, 75_600)
    assert (short["code"], short["required_credits"], short["available_credits"]) == ("insufficient_credits", 75.6, 50)
    assert short["error"].startswith("This request needs at least 75.6 credits") and "50 left" in short["error"]
    assert (empty["code"], empty["available_credits"]) == ("thinking_power_exhausted", 0)
    assert empty["error"] == unknown["error"] == (
        "You've reached your monthly thinking power. Add credits, upgrade, or wait for your reset.")
    assert unknown["code"] == "thinking_power_exhausted" and "available_credits" not in unknown
