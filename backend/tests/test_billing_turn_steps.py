"""A step started by the member's own running turn is part of that turn (Dec 3 2026 Free-plan fix).

A chat turn that scores an option starts the scoring step as its own AI operation and waits for it. On a tier
that allows one running operation per member (Free, Starter), the turn's own operation used to count against
the step, so scoring from chat was always refused. Now:

* the turn the step runs within is not counted against the step's concurrency (member or organization);
* everything else is unchanged: credits and holds, usage windows (the step is still an operation), runaway
  bounds, and every independent operation's concurrency limit;
* the turn must be the same member's live, authorized operation in the same organization and billing
  account, and not itself a step;
* the worker thread names the turn it runs; a scoring step refused by billing ends the chat turn with the
  plain scoring answer and no further AI round.

Every rate, limit and credit amount is a test fixture.
"""

from types import SimpleNamespace

import pytest

import app.billing_ai_operations as ai
from app.billing_ai_operations import AIBillingIsolationError, AIBillingStateError
from app.models_billing_phase12 import AIBillingOperation, AICapacityDecision
from tests.test_billing_ai_operations import authorize, operation, world


def _decision(session, op_id):
    return session.query(AICapacityDecision).filter_by(operation_id=op_id).one()


def _free(session, **overrides):
    return world(session, member={"max_concurrent": 1, **overrides}, organization={"max_concurrent": 2})


def test_a_step_within_the_members_running_turn_does_not_compete_with_it(db):
    session = db.session
    ns = _free(session)
    turn = authorize(session, ns)
    assert turn.outcome == "authorized"

    step = authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id)

    assert step.outcome == "authorized"
    evidence = _decision(session, step.operation_id).evidence_json
    assert evidence["within_operation"] == turn.operation_id
    assert evidence["member_concurrency"] == {"running": 0}


def test_an_independent_operation_keeps_the_concurrency_limit(db):
    session = db.session
    ns = _free(session)
    authorize(session, ns)

    independent = authorize(session, ns, step="score_next:1")

    assert independent.outcome == "capacity_denied"
    assert independent.reason_code == "member_concurrency"


def test_a_second_step_of_the_same_turn_waits_for_the_first(db):
    session = db.session
    ns = _free(session)
    turn = authorize(session, ns)
    assert authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id).outcome == "authorized"

    second = authorize(session, ns, step="score_next:2", within_operation_id=turn.operation_id)

    assert (second.outcome, second.reason_code) == ("capacity_denied", "member_concurrency")


def test_the_step_still_counts_in_the_usage_windows(db):
    session = db.session
    ns = _free(session, max_operations=2)
    turn = authorize(session, ns)
    assert authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id).outcome == "authorized"

    third = authorize(session, ns, step="score_next:2", within_operation_id=turn.operation_id)

    assert (third.outcome, third.reason_code) == ("capacity_denied", "member_window")


def test_the_step_still_needs_its_own_credits(db):
    session = db.session
    ns = world(session, credits=50, member={"max_concurrent": 1})  # each fixture hold is 36 credits
    turn = authorize(session, ns)
    assert turn.outcome == "authorized"

    step = authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id)

    assert step.outcome == "credit_exhausted"


def test_only_the_same_members_live_turn_can_hold_a_step(db):
    session = db.session
    ns = world(session, members=2, member={"max_concurrent": 1})
    turn = authorize(session, ns)
    teammate = ns.members[1]

    with pytest.raises(AIBillingIsolationError):
        authorize(session, ns, operation(session, ns, teammate), teammate, step="score_next:1",
                  within_operation_id=turn.operation_id)
    with pytest.raises(AIBillingStateError):
        authorize(session, ns, step="score_next:1", within_operation_id="no-such-turn")

    ai.release_without_billable_usage(session, operation_id=turn.operation_id)
    with pytest.raises(AIBillingStateError, match="no longer running"):
        authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id)


def test_a_step_cannot_start_steps_of_its_own(db):
    session = db.session
    ns = world(session, member={"max_concurrent": 3})
    turn = authorize(session, ns)
    step = authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id)

    with pytest.raises(AIBillingStateError, match="further steps"):
        authorize(session, ns, step="score_next:2", within_operation_id=step.operation_id)


def test_replaying_a_step_returns_its_recorded_result(db):
    session = db.session
    ns = _free(session)
    turn = authorize(session, ns)
    op_id = operation(session, ns)
    first = authorize(session, ns, op_id, step="score_next:1", within_operation_id=turn.operation_id)

    again = authorize(session, ns, op_id, step="score_next:1", within_operation_id=turn.operation_id)

    assert (again.outcome, again.operation_id) == (first.outcome, first.operation_id)
    with pytest.raises(ai.AIBillingConflictError):
        authorize(session, ns, op_id, step="score_next:1")  # same identity, different facts
    assert session.query(AIBillingOperation).filter_by(operation_id=op_id).count() == 1


# ---------------------------------------------------------------------------
# The runtime: the worker thread names its turn; only the same member's step runs within it
# ---------------------------------------------------------------------------

def _submit(monkeypatch, *, running, user_id):
    from app import billing_runtime_ai as rt

    seen = {}

    def fake_authorize(session, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(outcome="capacity_denied", required_credits=0, available_credits=0)

    monkeypatch.setattr(ai, "authorize_ai_operation", fake_authorize)
    monkeypatch.setattr(rt, "claim_modern_operation", lambda session, **_k: SimpleNamespace(
        id="op-step", status=None, error_code=None, metadata_json=None))
    monkeypatch.setattr(rt, "configured_candidates", lambda session, config: [("anthropic", "m")])
    token = rt._RUNNING_TURN.set(running)
    try:
        with pytest.raises(rt.ModernOperationRefused):
            rt.submit_modern_operation(
                SimpleNamespace(begin_nested=lambda: _Null(), commit=lambda: None),
                context=SimpleNamespace(organization_id="org"), user_id=user_id, operation_type="score_next",
                generate=None, max_output_tokens=100, config={}, provider_timeout_seconds=30,
            )
    finally:
        rt._RUNNING_TURN.reset(token)
    return seen


class _Null:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_a_step_submitted_on_the_turns_worker_names_that_turn(monkeypatch):
    assert _submit(monkeypatch, running=("turn-1", "u-1"), user_id="u-1")["within_operation_id"] == "turn-1"


@pytest.mark.parametrize("running", [None, ("turn-1", "someone-else")])
def test_an_operation_outside_a_turn_or_for_another_member_names_none(monkeypatch, running):
    assert "within_operation_id" not in _submit(monkeypatch, running=running, user_id="u-1")


# ---------------------------------------------------------------------------
# PostgreSQL: the same rules on the migrated database
# ---------------------------------------------------------------------------

@pytest.mark.skipif(not __import__("os").environ.get("TEST_DATABASE_URL"),
                    reason="local disposable PostgreSQL is not configured")
def test_postgres_a_free_members_chat_turn_can_score_and_an_independent_operation_cannot():
    from tests.test_billing_ai_operations import _migrated_engine, migrated_session

    engine = _migrated_engine()
    try:
        with migrated_session(engine) as session:
            ns = world(session, member={"max_concurrent": 1}, organization={"max_concurrent": 3})
            session.commit()
            turn = authorize(session, ns)
            session.commit()
            step = authorize(session, ns, step="score_next:1", within_operation_id=turn.operation_id)
            session.commit()
            independent = authorize(session, ns, step="score_next:2")
            session.commit()
            assert step.outcome == "authorized"
            assert (independent.outcome, independent.reason_code) == ("capacity_denied", "member_concurrency")
    finally:
        engine.dispose()
