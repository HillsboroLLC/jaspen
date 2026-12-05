"""Free model policy and the governed routing/hold/plan authorities it rests on.

One operation scope (the billed organization, as billing resolves it), one billed-plan answer, one governed
route plan for both a call and its credit hold. Free accounts only; paid routing, holds and charges unchanged.
"""
import uuid

import pytest
from flask import current_app

from app import billing_cutover as bc
from app.ai_governance import (
    FREE_MODEL_POLICY_CURRENT,
    FREE_MODEL_POLICY_ENV,
    FREE_MODEL_POLICY_HAIKU,
    FREE_MODEL_POLICY_HAIKU_SONNET_SCORING,
    ROUTE_ROUTINE,
    ROUTE_STANDARD,
    RouteInputs,
    classify_request,
    free_model_policy,
    free_policy_routes,
)
from app.models import AIOperation, Organization, OrganizationMember, User, UserSession
from tests.test_billing_runtime_readers import ALL, modern_org

HAIKU, SONNET, OPUS = "claude-haiku-4-5", "claude-sonnet-5", "claude-opus-4-8"
MODELS = {
    "claude_haiku": HAIKU, "claude_sonnet": SONNET, "claude_opus": OPUS,
    "gemini_flash": "gemini-2.5-flash", "gemini_pro": "gemini-3.8-flash",
}
LONG_TEXT = ("We are deciding whether to bid on a two-year facilities maintenance contract for a county school "
             "district, with a lower margin than usual and two technicians to hire.")


# ---------------------------------------------------------------------------
# The policy values (pure)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "CURRENT", "opus", "haiku-ish"])
def test_unset_or_unknown_policy_is_current(monkeypatch, value):
    monkeypatch.delenv(FREE_MODEL_POLICY_ENV, raising=False)
    assert free_model_policy({} if value is None else {FREE_MODEL_POLICY_ENV: value}) == FREE_MODEL_POLICY_CURRENT


def test_policy_values_are_read_case_insensitively():
    assert free_model_policy({FREE_MODEL_POLICY_ENV: " Haiku "}) == FREE_MODEL_POLICY_HAIKU
    assert free_model_policy({FREE_MODEL_POLICY_ENV: "haiku_sonnet_scoring"}) == FREE_MODEL_POLICY_HAIKU_SONNET_SCORING


@pytest.mark.parametrize("operation", ["conversation", "decision_capture", "decision_kit_classification",
                                       "scorecard_generation", "score_next", "knowledge_refresh"])
def test_haiku_policy_routes_every_call_to_haiku(operation):
    routes = free_policy_routes(FREE_MODEL_POLICY_HAIKU, operation_type=operation, provider_models=MODELS)
    assert routes[0] == {"provider": "anthropic", "model_key": "claude_haiku", "model": HAIKU}
    assert [r["provider"] for r in routes] == ["anthropic", "gemini"]


@pytest.mark.parametrize("operation", ["scorecard_generation", "score_next", "score_batch"])
def test_haiku_sonnet_scoring_keeps_sonnet_for_scoring(operation):
    routes = free_policy_routes(FREE_MODEL_POLICY_HAIKU_SONNET_SCORING, operation_type=operation,
                                provider_models=MODELS)
    assert routes[0]["model"] == SONNET and all("haiku" not in r["model"] for r in routes)


@pytest.mark.parametrize("operation", ["conversation", "decision_capture", "decision_kit_classification"])
def test_haiku_sonnet_scoring_uses_haiku_elsewhere(operation):
    routes = free_policy_routes(FREE_MODEL_POLICY_HAIKU_SONNET_SCORING, operation_type=operation,
                                provider_models=MODELS)
    assert routes[0]["model"] == HAIKU


def test_current_policy_returns_no_override():
    assert free_policy_routes(FREE_MODEL_POLICY_CURRENT, operation_type="conversation", provider_models=MODELS) is None


def test_an_unknown_prompt_is_never_read_as_a_short_routine_turn():
    assert classify_request(operation_type="context_summarization", text="")[0] == ROUTE_ROUTINE
    assert classify_request(operation_type="context_summarization", text="", text_known=False)[0] == ROUTE_STANDARD
    # A routine operation stays routine whatever its text.
    assert classify_request(operation_type="knowledge_refresh", text="", text_known=False)[0] == ROUTE_ROUTINE


# ---------------------------------------------------------------------------
# Fixtures: modern organizations a member can belong to
# ---------------------------------------------------------------------------

@pytest.fixture
def routing(app, monkeypatch):
    from app.routes import ai_agent

    monkeypatch.setenv(bc.SETTING, ALL)
    monkeypatch.setitem(app.config, "JASPEN_AI_ROUTER_MODE", "active")
    monkeypatch.setitem(app.config, "LLM_PROVIDER_MODELS", dict(MODELS))
    monkeypatch.setitem(app.config, "GEMINI_API_TIER", "free")
    monkeypatch.setattr(ai_agent, "_anthropic_api_key", lambda: "configured")
    monkeypatch.setattr(ai_agent, "_gemini_api_key", lambda: "configured")
    monkeypatch.delenv(FREE_MODEL_POLICY_ENV, raising=False)
    app.config.pop(FREE_MODEL_POLICY_ENV, None)
    return ai_agent


def _policy(app, monkeypatch, value):
    monkeypatch.setitem(app.config, FREE_MODEL_POLICY_ENV, value)


def _free_member(session):
    """The owner of a modern Free organization, with that organization active."""
    free = modern_org(session, plan="free", poison=False, row_plan="free")
    user = session.get(User, free.owner)
    user.active_organization_id = free.org
    session.flush()
    return user, free


def _join(session, user, ns, role="creator"):
    session.add(OrganizationMember(organization_id=ns.org, user_id=user.id, role=role, status="active"))
    session.flush()


def _thread_in(session, user, ns, thread_id=None):
    thread_id = thread_id or f"thread_{uuid.uuid4().hex[:12]}"
    session.add(UserSession(user_id=user.id, organization_id=ns.org, session_id=thread_id, payload={}))
    session.flush()
    return thread_id


def _first_model(ai_agent, user, *, org=None, operation_type="conversation", text=LONG_TEXT):
    with ai_agent.ai_customer_scope(user.id, org):
        routes, decision = ai_agent._resolve_governed_routes(
            [{"provider": "anthropic", "model_key": "claude_sonnet", "model": SONNET}],
            operation_type=operation_type, text=text,
            structured_output=operation_type in ai_agent._STRUCTURED_ROUTE_OPERATIONS)
    return routes[0]["model"], decision


# ---------------------------------------------------------------------------
# Free accounts only, by the billed organization's authoritative entitlement
# ---------------------------------------------------------------------------

def test_default_policy_leaves_free_routing_unchanged(app, db, routing):
    user, _free = _free_member(db.session)
    model, decision = _first_model(routing, user)
    assert model == SONNET and "free_model_policy" not in decision


def test_haiku_policy_moves_a_modern_free_member_to_haiku(app, db, routing, monkeypatch):
    user, _free = _free_member(db.session)
    _policy(app, monkeypatch, "haiku")
    for operation in ("conversation", "scorecard_generation", "decision_capture"):
        model, decision = _first_model(routing, user, operation_type=operation)
        assert model == HAIKU
        assert decision["free_model_policy"] == {"policy": "haiku", "operation_type": operation, "model": HAIKU}


def test_haiku_sonnet_scoring_policy_for_a_modern_free_member(app, db, routing, monkeypatch):
    user, _free = _free_member(db.session)
    _policy(app, monkeypatch, "haiku_sonnet_scoring")
    assert _first_model(routing, user, operation_type="conversation")[0] == HAIKU
    assert _first_model(routing, user, operation_type="scorecard_generation")[0] == SONNET
    assert _first_model(routing, user, operation_type="score_next")[0] == SONNET


@pytest.mark.parametrize("plan", ["starter", "essential", "team", "business"])
@pytest.mark.parametrize("policy", ["haiku", "haiku_sonnet_scoring"])
def test_paid_modern_organizations_keep_their_routing_under_any_free_policy(app, db, routing, monkeypatch,
                                                                            plan, policy):
    paid = modern_org(db.session, plan=plan, poison=False)
    user = db.session.get(User, paid.owner)
    user.active_organization_id = paid.org
    user.subscription_plan = "free"  # a free personal plan never moves a paid seat
    db.session.flush()
    before = {op: _first_model(routing, user, operation_type=op)[0]
              for op in ("conversation", "scorecard_generation", "knowledge_refresh")}
    _policy(app, monkeypatch, policy)
    after = {op: _first_model(routing, user, operation_type=op) for op in before}
    assert {op: model for op, (model, _d) in after.items()} == before
    assert all("free_model_policy" not in decision for _m, decision in after.values())


def test_a_paid_modern_plan_wins_over_a_stale_free_row(app, db, routing, monkeypatch):
    paid = modern_org(db.session, plan="essential", poison=False, row_plan="free")
    user = db.session.get(User, paid.owner)
    user.active_organization_id, user.subscription_plan = paid.org, "free"
    db.session.flush()
    _policy(app, monkeypatch, "haiku")
    assert _first_model(routing, user)[0] == SONNET


def test_legacy_billing_is_never_moved_by_the_policy(app, db, routing, monkeypatch, test_user):
    """Without an authoritative entitlement the policy does not apply, even to a legacy Free account."""
    _policy(app, monkeypatch, "haiku")
    model, decision = _first_model(routing, test_user)
    assert model == SONNET and "free_model_policy" not in decision


def test_a_lapsed_paid_organization_reads_as_free_like_every_other_gate(app, db, routing, monkeypatch):
    """A past-due paid organization's gates already read "free" (billing_current is false); the policy follows
    the same single answer rather than a rule of its own."""
    from app.models_billing_phase4 import BillingSubscription

    paid = modern_org(db.session, plan="essential", poison=False)
    user = db.session.get(User, paid.owner)
    user.active_organization_id = paid.org
    db.session.get(BillingSubscription, paid.sub.subscription.id).state = "past_due"
    db.session.flush()
    _policy(app, monkeypatch, "haiku")
    assert _first_model(routing, user)[0] == HAIKU


# ---------------------------------------------------------------------------
# Multi-organization members: the billed organization decides, never the active one alone
# ---------------------------------------------------------------------------

def test_the_scoped_billed_organization_decides_not_the_active_one(app, db, routing, monkeypatch):
    user, free = _free_member(db.session)
    paid = modern_org(db.session, plan="team", poison=False, row_plan="team")
    _join(db.session, user, paid)
    _policy(app, monkeypatch, "haiku")
    assert _first_model(routing, user, org=paid.org)[0] == SONNET  # active org is Free; the work is the team's
    user.active_organization_id = paid.org
    db.session.flush()
    assert _first_model(routing, user, org=free.org)[0] == HAIKU  # active org is paid; the work is Free


def test_a_turns_pinned_organization_decides(app, db, routing, monkeypatch):
    from app.session_access import pin_active_organization

    user, free = _free_member(db.session)
    paid = modern_org(db.session, plan="team", poison=False, row_plan="team")
    _join(db.session, user, paid)
    _policy(app, monkeypatch, "haiku")
    with current_app.test_request_context():
        pin_active_organization(user.id, paid.org)
        assert _first_model(routing, user)[0] == SONNET
        pin_active_organization(user.id, free.org)
        assert _first_model(routing, user)[0] == HAIKU


def test_an_operation_is_routed_and_held_for_its_threads_organization(app, db, routing, monkeypatch):
    """execute_customer_operation names the billed organization (the thread's) for routing and the hold."""
    from app import ai_runtime, billing_runtime_ai

    user, free = _free_member(db.session)
    paid = modern_org(db.session, plan="team", poison=False, row_plan="team")
    _join(db.session, user, paid)
    team_thread, free_thread = _thread_in(db.session, user, paid), _thread_in(db.session, user, free)
    db.session.commit()
    _policy(app, monkeypatch, "haiku")
    seen = {}

    def capture(user_arg, *, context, generate, reservation_model, **kwargs):
        seen["org"], seen["hold"] = context.organization_id, reservation_model
        seen["scope"] = routing._ai_customer_organization_id()  # what the call's own routing reads
        routes, _d = routing._resolve_governed_routes(
            [{"provider": "anthropic", "model": SONNET}], operation_type=kwargs["operation_type"],
            text=LONG_TEXT, structured_output=True)
        seen["model"] = routes[0]["model"]
        return {"value": None}, {}, {}

    monkeypatch.setattr(billing_runtime_ai, "execute_modern_operation", capture)
    for thread, org, model in ((team_thread, paid.org, SONNET), (free_thread, free.org, HAIKU)):
        ai_runtime.execute_customer_operation(
            user, generate=lambda: ("x", {}), operation_type="score_next", request_payload={"t": thread},
            model_type="orbit", thread_id=thread)
        assert seen == {"org": org, "scope": org, "hold": ("anthropic", model), "model": model}


def test_a_billed_organization_the_member_is_not_in_never_applies_the_policy(app, db, routing, monkeypatch):
    """Tenant isolation: a scope naming another tenant's organization is not read as the member's."""
    user, _free = _free_member(db.session)
    other_free = modern_org(db.session, plan="free", poison=False, row_plan="free")
    _policy(app, monkeypatch, "haiku")
    model, decision = _first_model(routing, user, org=other_free.org)
    assert model == SONNET and "free_model_policy" not in decision


def test_a_plan_lookup_failure_never_moves_a_customer(app, db, routing, monkeypatch):
    from app import billing_runtime_readers

    user, _free = _free_member(db.session)
    _policy(app, monkeypatch, "haiku")

    def broken(*_args, **_kwargs):
        raise RuntimeError("lookup failed")

    monkeypatch.setattr(billing_runtime_readers, "billed_entitlement_plan", broken)
    model, decision = _first_model(routing, user)
    assert model == SONNET and "free_model_policy" not in decision


def test_no_customer_means_no_policy(app, db, routing, monkeypatch):
    _policy(app, monkeypatch, "haiku")
    with current_app.test_request_context("/"):
        routes, decision = routing._resolve_governed_routes(
            [{"provider": "anthropic", "model": SONNET}], operation_type="conversation", text=LONG_TEXT)
    assert routes[0]["model"] == SONNET and "free_model_policy" not in decision


# ---------------------------------------------------------------------------
# One governed route plan for a call and its credit hold
# ---------------------------------------------------------------------------

def _hold(ai_agent, user, operation_type, *, org=None, inputs=None, model_type="orbit"):
    with ai_agent.ai_customer_scope(getattr(user, "id", None), org):
        return ai_agent._operation_reservation_route(model_type, operation_type, route_inputs=inputs)


def _generation_first_route(ai_agent, user, operation_type, inputs, *, org=None):
    with ai_agent.ai_customer_scope(getattr(user, "id", None), org):
        plan = ai_agent._operation_route_plan(
            inputs.model_selection, operation_type=operation_type, strategy_objective=inputs.strategy_objective,
            system_prompt=inputs.system_prompt, messages=inputs.messages, routing_signals=inputs.routing_signals)
    return plan["routes"][0]["provider"], plan["routes"][0]["model"]


@pytest.mark.parametrize("operation_type,signals,expected", [
    ("knowledge_refresh", {}, HAIKU),
    ("scorecard_generation", {}, SONNET),
    ("execution_plan", {}, SONNET),
    ("scorecard_generation", {"attachment_count": 3, "alternatives_count": 4, "validation_failures": 1}, OPUS),
    ("context_summarization", {}, SONNET),
])
def test_a_paid_operations_hold_is_priced_at_the_model_its_call_routes_to(app, db, routing, operation_type,
                                                                          signals, expected):
    paid = modern_org(db.session, plan="essential", poison=False)
    user = db.session.get(User, paid.owner)
    inputs = RouteInputs(model_selection={"model_type": "orbit", "llm_model": SONNET},
                         system_prompt="You are Jaspen.", messages=[{"role": "user", "content": LONG_TEXT}],
                         routing_signals=signals)
    hold = _hold(routing, user, operation_type, inputs=inputs)
    assert hold == _generation_first_route(routing, user, operation_type, inputs) == ("anthropic", expected)


def test_a_hold_before_the_prompt_exists_keeps_the_operations_class(app, db, routing):
    """No inputs: the hold never drops to a short-turn model; structured work holds at its structured model."""
    paid = modern_org(db.session, plan="essential", poison=False)
    user = db.session.get(User, paid.owner)
    assert _hold(routing, user, "context_summarization")[1] == SONNET
    assert _hold(routing, user, "score_next")[1] == SONNET
    assert _hold(routing, user, "knowledge_refresh")[1] == HAIKU


@pytest.mark.parametrize("model_type,model", [("pluto", HAIKU), ("orbit", SONNET), ("titan", OPUS)])
def test_shadow_router_holds_at_the_model_type_it_runs(app, db, routing, monkeypatch, model_type, model):
    """Legacy (shadow) routing runs the model type's model; the hold is unchanged."""
    monkeypatch.setitem(app.config, "JASPEN_AI_ROUTER_MODE", "shadow")
    paid = modern_org(db.session, plan="essential", poison=False)
    user = db.session.get(User, paid.owner)
    assert _hold(routing, user, "score_next", model_type=model_type) == ("anthropic", model)


def test_free_policy_holds_match_the_policy_model(app, db, routing, monkeypatch):
    user, _free = _free_member(db.session)
    _policy(app, monkeypatch, "haiku_sonnet_scoring")
    assert _hold(routing, user, "score_next") == ("anthropic", SONNET)
    assert _hold(routing, user, "decision_kit_classification") == ("anthropic", HAIKU)
    _policy(app, monkeypatch, "haiku")
    assert _hold(routing, user, "score_next") == ("anthropic", HAIKU)


def test_free_conversation_hold_and_reply_route_agree(app, db, routing, monkeypatch):
    user, _free = _free_member(db.session)
    _policy(app, monkeypatch, "haiku")
    with routing.ai_customer_scope(user.id):
        hold = routing._conversation_reservation_model(LONG_TEXT, [], {"model_type": "orbit"})
        plan = routing._conversation_route_plan(LONG_TEXT, [], {"model_type": "orbit"})
    assert hold == ("anthropic", HAIKU) == (plan["routes"][0]["provider"], plan["routes"][0]["model"])


def test_text_operations_pass_their_route_inputs_to_the_hold(app, db, routing, monkeypatch):
    from app import ai_runtime, billing_runtime_ai

    paid = modern_org(db.session, plan="essential", poison=False)
    user = db.session.get(User, paid.owner)
    user.active_organization_id = paid.org
    db.session.commit()
    seen = {}

    def capture(user_arg, *, reservation_model, **kwargs):
        seen["hold"] = reservation_model
        return {"value": "ok"}, {}, {}

    monkeypatch.setattr(billing_runtime_ai, "execute_modern_operation", capture)
    ai_runtime.execute_customer_text_operation(
        user, messages=[{"role": "user", "content": "thanks"}], system_prompt="Summarize.",
        operation_type="context_summarization", model_type="orbit")
    assert seen["hold"] == ("anthropic", HAIKU)  # the router's short-turn model, as the call itself uses


# ---------------------------------------------------------------------------
# One billed-plan answer
# ---------------------------------------------------------------------------

def test_billed_plan_matches_the_rule_every_caller_used(app, db, monkeypatch, test_user):
    from app.billing_config import effective_plan_key
    from app.billing_runtime_readers import billed_plan, modern_entitlement_plan_for

    monkeypatch.setenv(bc.SETTING, ALL)
    paid = modern_org(db.session, plan="team", poison=True)
    owner = db.session.get(User, paid.owner)
    owner.active_organization_id = paid.org
    db.session.flush()
    with current_app.test_request_context():
        assert billed_plan(owner, app_config=current_app.config) == ("team", "team")
        assert billed_plan(test_user, app_config=current_app.config) == (
            modern_entitlement_plan_for(test_user, app_config=current_app.config)
            or effective_plan_key(test_user, current_app.config), None)


def test_billed_plan_follows_the_operations_organization(app, db, monkeypatch):
    """The caller passes the organization of the project it authorized; without one, the context organization."""
    from app.billing_runtime_readers import billed_plan_key
    from app.models import UserSession

    monkeypatch.setenv(bc.SETTING, ALL)
    user, _free = _free_member(db.session)
    paid = modern_org(db.session, plan="team", poison=False, row_plan="team")
    _join(db.session, user, paid)
    team_thread = _thread_in(db.session, user, paid)
    with current_app.test_request_context():
        assert billed_plan_key(user, app_config=current_app.config) == "free"
        project = db.session.query(UserSession).filter_by(session_id=team_thread).first()
        assert billed_plan_key(user, organization_id=project.organization_id, app_config=current_app.config) == "team"


# ---------------------------------------------------------------------------
# Gemini privacy: intact, and stricter where a stale row disagrees with the entitlement
# ---------------------------------------------------------------------------

def _gemini(ai_agent, user, org=None):
    with ai_agent.ai_customer_scope(user.id, org):
        return ai_agent.gemini_permitted_for_customer()


def test_gemini_is_withheld_from_a_business_entitlement_with_a_stale_row(app, db, routing):
    business = modern_org(db.session, plan="business", poison=False, row_plan="team")  # stale row: Team; entitlement: Business
    user = db.session.get(User, business.owner)
    user.active_organization_id = business.org
    db.session.flush()
    assert _gemini(routing, user) is False


def test_gemini_is_withheld_for_billed_business_work_while_a_free_org_is_active(app, db, routing):
    user, _free = _free_member(db.session)
    business = modern_org(db.session, plan="business", poison=False, row_plan="business")
    _join(db.session, user, business)
    assert _gemini(routing, user, org=business.org) is False


def test_gemini_keeps_the_previous_active_org_protection(app, db, routing):
    """Before, the active organization's stored plan decided; that protection still holds."""
    user, free = _free_member(db.session)
    business = modern_org(db.session, plan="business", poison=False, row_plan="business")
    _join(db.session, user, business)
    user.active_organization_id = business.org
    db.session.flush()
    assert _gemini(routing, user, org=free.org) is False


def test_gemini_is_permitted_for_free_and_team_work(app, db, routing):
    user, _free = _free_member(db.session)
    assert _gemini(routing, user) is True
    team = modern_org(db.session, plan="team", poison=False, row_plan="team")
    team_user = db.session.get(User, team.owner)
    team_user.active_organization_id = team.org
    db.session.flush()
    assert _gemini(routing, team_user) is True


def test_gemini_paid_tier_is_unchanged(app, db, routing, monkeypatch):
    business = modern_org(db.session, plan="business", poison=False)
    user = db.session.get(User, business.owner)
    monkeypatch.setitem(app.config, "GEMINI_API_TIER", "paid")
    assert _gemini(routing, user) is True


def test_gemini_lookup_failure_keeps_the_stored_plan_checks(app, db, routing, monkeypatch):
    from app import billing_runtime_readers

    business = modern_org(db.session, plan="business", poison=False, row_plan="business")
    user = db.session.get(User, business.owner)
    user.active_organization_id = business.org
    db.session.flush()

    def broken(*_args, **_kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(billing_runtime_readers, "billed_plan_key", broken)
    assert _gemini(routing, user) is False


# ---------------------------------------------------------------------------
# Audit: modern operations record the router mode that actually chose their models
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["active", "shadow"])
def test_modern_operations_record_the_real_router_mode(app, db, monkeypatch, mode):
    from app.billing_runtime_ai import claim_modern_operation

    monkeypatch.setitem(app.config, "JASPEN_AI_ROUTER_MODE", mode)
    paid = modern_org(db.session, plan="essential", poison=False)
    op = claim_modern_operation(db.session, user_id=paid.owner, organization_id=paid.org,
                                operation_type="conversation")
    stored = db.session.get(AIOperation, op.id)
    assert (stored.router_mode, stored.policy_mode) == (mode, "phase12")
