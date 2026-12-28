"""The one check before a first reply is delivered: criteria, untraceable figures and who pays for a discarded draft.

Scripted providers only. ``_install_reply_rounds`` answers each provider call with the next round and fails on an
unexpected extra call, so the number of rounds is also the number of calls allowed.
"""

import json
import types
import uuid

import pytest

from app import db as _db
from app.ai_providers import observer
from app.models import AIOperation, AIProviderAttempt, Scorecard, UsageEvent, User, UserSession
from tests.journeys import test_turn_project_tools as tools
from tests.journeys.test_conversation_turn_lifecycle import _settle_meter, _sse_events
from tests.journeys.test_free_session_blockers import (
    COMPLETE, PARTIAL, RUBRIC_CRITERIA, _CutOffModel, _install_reply_rounds,
)
from tests.journeys.test_turn_project_tools import (  # noqa: F401  (fixtures)
    _disable_rate_limiting_for_this_file, team,
)

DECISION = "Should we keep our current partner or open a depot? We have three weeks and two technicians."
PROSE = "Reliability and cash flow are the main trade-offs."
LABEL = "[unconfirmed figure]"
BOTH = [pytest.param(stream, provider, id=f"{'stream' if stream else 'json'}-{provider}")
        for stream in (False, True) for provider in ("anthropic", "gemini")]


def stated(prose, needs=None, requirement="none"):
    choice = {"options": [], "rubric_requirement": requirement}
    if needs is not None:
        choice["needs_criteria"] = needs
    return f"{prose}\n\n[[choice]]\n{json.dumps(choice)}\n[[/choice]]"


def _routes(monkeypatch, *providers, model=None):
    from app.routes import ai_agent
    real = ai_agent._conversation_route_plan

    def plan(*args, **kwargs):
        result = real(*args, **kwargs)
        first = result["routes"][0]
        result["routes"] = [{**first, "provider": provider, "model": model or first["model"]} for provider in providers]
        return result

    monkeypatch.setattr(ai_agent, "_conversation_route_plan", plan)


def _start(client, app, user, *, stream=False, message=DECISION):
    thread_id = "thread_" + uuid.uuid4().hex[:16]
    response = client.post(tools.START_URL + ("?stream=1" if stream else ""), headers=tools._headers(app, user),
                           json={"thread_id": thread_id, "message": message})
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert response.status_code == 200, payload
    if stream:
        assert "".join(e.get("text") or "" for e in events if e.get("type") == "delta") == payload["reply"]
    return thread_id, payload


def _cards(payload):
    return [m["artifact"]["data"] for m in payload["artifact_messages"] if m["artifact"]["type"] == "rubric"]


# ── Criteria ──

@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("draft,retry", [
    (PROSE, stated(PROSE, True)),
    (stated(PROSE, True), stated(PROSE, True)),
    (stated(PROSE, True), PROSE),
    (stated(PROSE), stated(PROSE, requirement="new")),
    (PROSE, PROSE),
], ids=["unstated-then-needed", "none-but-needed", "needed-then-unstated", "none-then-new", "never-stated"])
def test_needed_criteria_always_arrive_as_an_unapproved_proposal(
    client, app, db, team, monkeypatch, stream, provider, draft, retry,
):
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [(draft, []), (retry, [])])
    thread_id, payload = _start(client, app, team["owner"], stream=stream)

    assert len(calls) == 2
    assert payload["reply"].startswith(PROSE) and payload["reply"].count(PROSE) == 1
    [card] = _cards(payload)
    assert card["status"] == "proposed"
    assert [c["label"] for c in card["criteria"]][:2] == ["Market opportunity", "Financial viability"]
    assert sum(c["weight_pct"] for c in card["criteria"]) == 100
    session = UserSession.query.filter_by(session_id=thread_id).one().payload
    rubric = session["scoring_rubric"]
    assert (rubric["source"], rubric["approval_status"]) == ("jaspen_proposed", "proposed")
    assert rubric["presented_at"] and not rubric.get("approved_by_user_at")
    assert [m["artifact"]["data"] for m in session["chat_history"] if m.get("artifact")] == [card]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_starter_criteria_can_be_approved_and_scored(client, app, db, team, monkeypatch, stream):
    from app.decision_state import rubric_is_scoring_authorized
    from app.routes import ai_agent

    _routes(monkeypatch, "anthropic")
    _install_reply_rounds(monkeypatch, [(PROSE, []), (stated(PROSE, True), [])])
    thread_id, payload = _start(client, app, team["owner"], stream=stream)
    before = UserSession.query.filter_by(session_id=thread_id).one().payload["scoring_rubric"]
    assert not rubric_is_scoring_authorized(before)

    response = client.post(f"/api/v1/ai-agent/threads/{thread_id}/rubric/approve",
                           headers=tools._headers(app, team["owner"]), json={"version": _cards(payload)[0]["version"]})
    assert response.status_code == 200 and response.get_json()["approved"] is True
    _db.session.expire_all()
    session = UserSession.query.filter_by(session_id=thread_id).one().payload
    assert rubric_is_scoring_authorized(session["scoring_rubric"])
    with app.test_request_context():
        assert ai_agent._guard_mutation_tool("generate_scorecard", user_turn_count=2, mutations_this_turn=0,
                                             user_message="Score it now", user_request_quote="Score it now",
                                             session=session) is None
    # A later turn, saved as a whole, keeps the one approved table and every message.
    _install_reply_rounds(monkeypatch, [("Noted.", [])])
    client.post("/api/v1/ai-agent/conversation/continue" + ("?stream=1" if stream else ""),
                headers=tools._headers(app, team["owner"]), json={"thread_id": thread_id, "message": "Thanks"}).get_data()
    _db.session.expire_all()
    after = UserSession.query.filter_by(session_id=thread_id).one().payload
    assert after["scoring_rubric"] == session["scoring_rubric"]
    assert after["chat_history"][:len(session["chat_history"])] == session["chat_history"]
    assert [m.get("content") for m in after["chat_history"]][-2:] == ["Thanks", "Noted."]
    assert [m["artifact"]["data"]["status"] for m in after["chat_history"] if m.get("artifact")] == ["approved"]


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("rounds", [
    [stated("Hello. What are you deciding?", False)],
    ["Hello. What are you deciding?", stated("Hello. What are you deciding?", False)],
], ids=["stated", "stated-on-retry"])
def test_a_greeting_gets_no_criteria_table(client, app, db, team, monkeypatch, stream, provider, rounds):
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [(text, []) for text in rounds])
    thread_id, payload = _start(client, app, team["owner"], stream=stream, message="Hello there")
    assert len(calls) == len(rounds)
    assert payload["reply"].startswith("Hello. What are you deciding?")
    assert _cards(payload) == []
    assert not UserSession.query.filter_by(session_id=thread_id).one().payload.get("scoring_rubric")


def test_saved_criteria_need_no_statement_and_no_retry(client, app, db, team, monkeypatch):
    _routes(monkeypatch, "anthropic")
    calls = _install_reply_rounds(monkeypatch, [("", [("set_scoring_rubric", RUBRIC_CRITERIA)]), (PROSE, [])])
    _thread, payload = _start(client, app, team["owner"])
    assert len(calls) == 2 and len(_cards(payload)) == 1


def test_starter_criteria_never_replace_the_users_own(client, app, db, team, monkeypatch):
    _routes(monkeypatch, "anthropic")
    failed = ("", [("set_scoring_rubric", {"criteria": [], "criteria_source": "user"})])
    _install_reply_rounds(monkeypatch, [failed, (PROSE, []), (stated(PROSE, True), [])])
    _thread, payload = _start(client, app, team["owner"])
    assert _cards(payload) == [] and payload["reply"].startswith(PROSE)


def test_a_later_turn_is_not_asked_to_state_anything(client, app, db, team, monkeypatch):
    _routes(monkeypatch, "anthropic")
    calls = _install_reply_rounds(monkeypatch, [(stated(PROSE, False), []), ("Most firms earn 18%. Reliability matters.", [])])
    thread_id, _payload = _start(client, app, team["owner"])
    response = client.post("/api/v1/ai-agent/conversation/continue", headers=tools._headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "Tell me more."})
    assert response.get_json()["reply"] == "Reliability matters."
    assert len(calls) == 2


# ── Figures ──

@pytest.mark.parametrize("stream,provider", BOTH)
def test_one_retry_covers_criteria_and_figures(client, app, db, team, monkeypatch, stream, provider):
    _routes(monkeypatch, provider)
    draft = "Most firms earn 18%. Can you hire both technicians within 30 days?"
    retry = stated("You have 3 weeks. Can you hire both technicians in time?", True)
    calls = _install_reply_rounds(monkeypatch, [(draft, []), (retry, [])])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    note = calls[1]["messages"][-1]["content"]
    assert "Most firms earn 18%." in str(note) and "within 30 days?" in str(note) and "needs_criteria" in str(note)
    assert len(calls) == 2 and len(_cards(payload)) == 1
    assert payload["reply"] == retry


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("prose,delivered", [
    ("You have 3 weeks. Most firms earn 18%. Can you hire both technicians within 30 days?",
     f"You have 3 weeks. Can you hire both technicians within {LABEL} days?"),
    ("Most firms earn 18%.", f"Most firms earn {LABEL}."),
], ids=["question-and-fact-kept", "nothing-else-left"])
def test_a_figure_that_survives_the_retry_is_never_shown(
    client, app, db, team, monkeypatch, stream, provider, prose, delivered,
):
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [(stated(prose, False), []), (stated(prose, False), [])])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert len(calls) == 2
    assert payload["reply"] == stated(delivered, False)


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_corrected_reply_replaces_earlier_words_once(client, app, db, team, monkeypatch, stream, provider):
    """Words beside saved work reach the user through the full rewrite, never twice; the saved work stays."""
    _routes(monkeypatch, provider)
    rounds = [("I saved your staffing need.", [("set_option_attributes", COMPLETE)]),
              (stated("Most firms earn 18%.", False), []),
              (stated("I saved your staffing need. " + PROSE, False), [])]
    calls = _install_reply_rounds(monkeypatch, rounds)
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert payload["reply"] == stated("I saved your staffing need. " + PROSE, False)
    assert "including anything you wrote beside a tool call" in str(calls[2]["messages"][-1]["content"])
    assert any(m["tool"] == "set_option_attributes" and m["success"] for m in payload["mutations"])


def test_a_statement_with_no_words_is_not_a_reply(app, db, team):
    from app.routes import ai_agent
    with app.test_request_context():
        context = dict(session={}, actions=[], user_message="", user_id=team["owner"].id, thread_id="none", project=None)
        assert ai_agent._deliverable_reply(stated("", False), **context) == ""
        assert ai_agent._deliverable_reply("The math so far (annual):", **context) == ""


# ── Who pays for a discarded draft (legacy billing) ──

MODEL = "claude-sonnet-5"


def _billed(client, app, db, team, monkeypatch, rounds, *, plan, stream, providers=("anthropic",)):
    owner = User.query.get(team["owner"].id)
    owner.subscription_plan = plan
    team["org"].plan_key = plan
    _db.session.commit()
    _settle_meter(owner)
    _routes(monkeypatch, *providers, model=MODEL)
    calls = _install_reply_rounds(monkeypatch, list(rounds))
    _cut_off_reply(monkeypatch)
    before = tools._balance(owner)
    thread_id, payload = _start(client, app, owner, stream=stream)
    charged = before - tools._balance(owner)
    [operation] = AIOperation.query.filter_by(thread_id=thread_id).all()
    [event] = UsageEvent.query.filter_by(thread_id=thread_id).all()
    attempts = AIProviderAttempt.query.filter_by(operation_id=operation.id).order_by(AIProviderAttempt.sequence).all()
    session = UserSession.query.filter_by(session_id=thread_id).one().payload
    # The balance, the operation, the usage event and the project's usage all agree.
    assert charged == operation.charged_credits == event.credits_charged == session["usage_summary"]["credits_charged"]
    assert event.total_tokens == session["usage_events"][-1]["total_tokens"]
    evidence = [(a.outcome, a.provider, a.model, a.input_tokens, a.output_tokens, a.customer_billable) for a in attempts]
    return {"charged": charged, "tokens": event.total_tokens, "attempts": evidence, "calls": len(calls),
            "payload": payload, "operation": operation}


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("plan", ["free", "essential"])
def test_a_discarded_draft_is_recorded_but_never_charged(client, app, db, team, monkeypatch, plan, stream, provider):
    bill = lambda rounds: _billed(client, app, db, team, monkeypatch, rounds,  # noqa: E731
                                  plan=plan, stream=stream, providers=(provider,))
    alone = bill([(stated(PROSE, False), [])])
    retried = bill([(PROSE, []), (stated(PROSE, False), [])])

    tokens = (50, 10) if provider == "anthropic" else (10, 5)
    assert alone["charged"] > 0 and (alone["calls"], retried["calls"]) == (1, 2)
    assert (retried["charged"], retried["tokens"]) == (alone["charged"], alone["tokens"])
    assert alone["attempts"] == [("succeeded", provider, MODEL, *tokens, True)]
    assert retried["attempts"] == [("discarded_draft", provider, MODEL, *tokens, False), *alone["attempts"]]
    absorbed = retried["operation"].total_provider_cost_usd - retried["operation"].successful_provider_cost_usd
    assert absorbed == alone["operation"].total_provider_cost_usd > 0
    assert retried["payload"]["usage"].get("failover_attempted") is False


@pytest.mark.parametrize("stream,provider", BOTH)
def test_genuine_tool_work_before_a_discarded_draft_stays_charged(
    client, app, db, team, monkeypatch, stream, provider,
):
    save = ("", [("set_option_attributes", COMPLETE)])
    bill = lambda rounds: _billed(client, app, db, team, monkeypatch, rounds,  # noqa: E731
                                  plan="essential", stream=stream, providers=(provider,))
    alone = bill([save, (stated(PROSE, False), [])])
    retried = bill([save, (PROSE, []), (stated(PROSE, False), [])])
    assert alone["charged"] > 0 and retried["charged"] == alone["charged"]
    assert retried["tokens"] == alone["tokens"]
    assert [a[0] for a in retried["attempts"]] == ["discarded_draft", "succeeded"]


# ── The held draft: what is delivered when the corrective call fails ──

CUT = "Reliability and cash"
SAVED = ("I saved your staffing need.", [("set_option_attributes", COMPLETE)])


def _failed_correction(kind):
    from app.routes import ai_agent
    from tests.test_credit_stop_confirmation import _credit_stop
    return {"outage": lambda: RuntimeError("503 overloaded"), "credit_stop": _credit_stop,
            "context_limit": lambda: ai_agent.ContextBudgetOverflow("context full"),
            "empty": lambda: ("", []), "cut_off": lambda: (CUT, [])}[kind]()


def _cut_off_reply(monkeypatch):
    """The provider reports that the scripted reply ``CUT`` ran out of room."""
    from app.routes import ai_agent
    create, request = ai_agent._anthropic_message_create, ai_agent._gemini_openai_request

    def cut_create(client, **kwargs):
        response, model = create(client, **kwargs)
        message = response.stream.message if kwargs.get("stream") and hasattr(response, "stream") else response
        if any(getattr(block, "text", None) == CUT for block in getattr(message, "content", None) or []):
            message.stop_reason = "max_tokens"
        return response, model

    def cut_request(**kwargs):
        response = request(**kwargs)
        for choice in response.payload["choices"]:
            if (choice.get("message") or {}).get("content") == CUT:
                choice["finish_reason"] = "length"
        return response

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", cut_create)
    monkeypatch.setattr(ai_agent, "_gemini_openai_request", cut_request)


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("failover", [False, True], ids=["one-provider", "failover"])
@pytest.mark.parametrize("saved", [False, True], ids=["nothing-saved", "facts-saved"])
@pytest.mark.parametrize("kind", ["outage", "credit_stop", "context_limit", "empty", "cut_off"])
def test_a_failed_correction_delivers_the_held_draft_once(
    client, app, db, team, monkeypatch, stream, provider, failover, saved, kind,
):
    other = {"anthropic": "gemini", "gemini": "anthropic"}[provider]
    bill = lambda rounds: _billed(client, app, db, team, monkeypatch, rounds,  # noqa: E731
                                  plan="essential", stream=stream, providers=(provider, other) if failover else (provider,))
    before = [SAVED] if saved else []
    alone = bill([*before, (stated(PROSE, False), [])])
    draft = PROSE + " Can you hire within 30 days?"
    held = bill([*before, (draft, []), _failed_correction(kind)])

    words = f"{PROSE} Can you hire within {LABEL} days?"
    assert held["payload"]["reply"] == (f"{SAVED[0]}\n\n{words}" if saved else words)
    assert held["calls"] == len(before) + 2  # no other provider is asked
    assert [card["status"] for card in _cards(held["payload"])] == ["proposed"]
    # The draft is charged as the delivered reply, once; the failed attempt is Jaspen's.
    assert (held["charged"], held["tokens"]) == (alone["charged"], alone["tokens"]) and held["charged"] > 0
    assert [a for a in held["attempts"] if a[5]] == alone["attempts"]
    assert len([a for a in held["attempts"] if not a[5]]) == (0 if kind in {"credit_stop", "context_limit"} else 1)
    saved_tools = [m["tool"] for m in held["payload"]["mutations"] if m["success"]]
    assert saved_tools == (["set_option_attributes"] if saved else []) + ["set_scoring_rubric"]


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_held_draft_loses_a_choice_nobody_can_use(client, app, db, team, monkeypatch, stream, provider):
    """A held draft gets the same guards: buttons that depend on unsaved criteria are removed."""
    _routes(monkeypatch, provider)
    draft = PROSE + '\n\n[[choice]]\n{"options":[{"label":"Use this rubric"}],"rubric_requirement":"new"}\n[[/choice]]'
    _install_reply_rounds(monkeypatch, [(draft, []), RuntimeError("503 overloaded")])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert payload["reply"].startswith(PROSE) and len(_cards(payload)) == 1


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_draft_that_needs_no_criteria_gets_none_when_its_correction_fails(
    client, app, db, team, monkeypatch, stream, provider,
):
    _routes(monkeypatch, provider)
    _install_reply_rounds(monkeypatch, [(stated(PROSE + " Is 30 days enough?", False), []), RuntimeError("503")])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert payload["reply"] == stated(f"{PROSE} Is {LABEL} days enough?", False) and _cards(payload) == []


# ── Scoring in the first turn ──

SCORE_NOW = "Should we open a depot or stay with our partner? Score it now."


def _score(name, quote):
    return "", [("generate_scorecard", {"name": name, "idea_description": name, "user_request_quote": quote})]


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("closing", [
    stated(PROSE, True), PROSE, stated(PROSE, requirement="existing"),
], ids=["needed", "unstated", "existing"])
def test_scoring_at_once_brings_no_criteria_and_no_retry(
    client, app, db, team, monkeypatch, stream, provider, closing,
):
    from tests.test_decision_flow_stabilization import modules
    strategy, _agent = modules()
    monkeypatch.setattr(strategy, "get_llm_client", lambda: object())
    monkeypatch.setattr(strategy, "_generate_jaspen_scorecard", lambda *_a, **_k: (
        {"jaspen_score": 61, "dimensions": {"fit": {"score": 61, "confidence": "medium"}}},
        {"provider": "test", "model": MODEL, "input_tokens": 1, "output_tokens": 1}))
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [_score("Open a depot", "Score it now"), (closing, [])])
    thread_id, payload = _start(client, app, team["owner"], stream=stream, message=SCORE_NOW)
    assert len(calls) == 2 and payload["reply"] == closing
    assert _cards(payload) == [] and [m["tool"] for m in payload["mutations"]] == ["generate_scorecard"]

    _install_reply_rounds(monkeypatch, [_score("Stay with our partner", "score the other one too"), ("Done.", [])])
    response = client.post("/api/v1/ai-agent/conversation/continue", headers=tools._headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "Please score the other one too"})
    assert response.status_code == 200
    _db.session.expire_all()
    rubrics = [(card.data.get("scoring_rubric") or {}).get("criteria")
               for card in Scorecard.query.filter_by(thread_id=thread_id)]
    assert len(rubrics) == 2 and rubrics[0] == rubrics[1]  # both options judged on the same criteria


def test_a_cut_off_request_is_absorbed_like_any_discarded_response(client, app, db, team, monkeypatch):
    from app.routes import ai_agent
    charges = []
    for steps in ([], [("max_tokens", PARTIAL)]):
        thread_id = f"t-absorb-{len(steps)}-{uuid.uuid4().hex[:6]}"
        tools._seed_project(team["owner"], team["org"], thread_id)
        tools._install_scripted_model(monkeypatch, [])
        model = _CutOffModel(steps)
        monkeypatch.setattr(ai_agent, "_anthropic_message_create", model.create)
        response = client.post("/api/v1/ai-agent/conversation/continue", headers=tools._headers(app, team["owner"]),
                               json={"thread_id": thread_id, "message": "We need two certified technicians."})
        assert response.status_code == 200 and len(model.calls) == len(steps) + 1
        [operation] = AIOperation.query.filter_by(thread_id=thread_id).all()
        charges.append(operation.charged_credits)
        outcomes = [a.outcome for a in AIProviderAttempt.query.filter_by(operation_id=operation.id)
                    .order_by(AIProviderAttempt.sequence)]
        assert outcomes == ["tool_input_cut_off"] * len(steps) + ["succeeded"]
    assert charges[0] == charges[1] > 0


@pytest.mark.parametrize("draft,retry,delivered", [
    (PROSE, stated(PROSE, False), 2), (stated("Most firms earn 18%. " + PROSE, False), stated(PROSE, False), 2),
    (PROSE, "", 1), (PROSE, RuntimeError("503 overloaded"), 1),
], ids=["unstated", "figure", "empty-correction", "failed-correction"])
def test_modern_billing_settles_only_the_delivered_attempt(app, db, team, monkeypatch, draft, retry, delivered):
    """The corrective call opens a new Phase 12 attempt, so the discarded one stays Jaspen-absorbed as before."""
    from app.billing_runtime_ai import Phase12CallRecorder
    from app.routes import ai_agent

    ctx = types.SimpleNamespace(attempts=0, recorded=[], check_call=lambda **_k: {}, now=lambda: None)
    ctx.begin_attempt = lambda: setattr(ctx, "attempts", ctx.attempts + 1) or ctx.attempts
    ctx.record_call = lambda **kwargs: ctx.recorded.append((kwargs["attempt_number"], kwargs["outcome"]))
    recorder = Phase12CallRecorder(ctx)
    _routes(monkeypatch, "anthropic")
    _install_reply_rounds(monkeypatch, [(draft, []), retry if isinstance(retry, Exception) else (retry, [])])
    scripted = ai_agent._anthropic_message_create

    def observed(client, *, model_name, **kwargs):
        call = observer.announce("anthropic", model_name, max_output_tokens=10, input_chars=10)
        try:
            result = scripted(client, model_name=model_name, **kwargs)
        except RuntimeError:
            call.report("failed")
            raise
        call.report("succeeded", input_tokens=50, output_tokens=10)
        return result

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", observed)
    thread_id = "thread_" + uuid.uuid4().hex[:16]
    tools._seed_project(team["owner"], team["org"], thread_id)
    with app.test_request_context(), observer.observing(recorder):
        ai_agent._generate_assistant_reply_core(
            DECISION, [], {}, {"model_type": "pluto", "llm_model": MODEL}, session={"session_id": thread_id},
            user=team["owner"], user_id=team["owner"].id, thread_id=thread_id)
    second = "failed" if isinstance(retry, Exception) else "succeeded"
    assert ctx.recorded == [(1, "succeeded"), (2, second)] and recorder.delivered_attempt == delivered


def test_absorbing_a_draft_keeps_other_usage_and_runs_on_component_rounds():
    from app.routes import ai_agent
    draft = {**ai_agent._completed_provider_round(provider="p", model=MODEL, input_tokens=100, output_tokens=20),
             "outcome": "discarded_draft"}
    rounds = [ai_agent._completed_provider_round(provider="p", model=MODEL, input_tokens=7, output_tokens=3), draft]
    error = RuntimeError()
    ai_agent._attach_context_budget_interruption_usage(
        error, provider="p", model=MODEL, input_tokens=107, output_tokens=23, context_budget_manifest=None,
        last_request_input_tokens=100, completed_rounds=rounds)
    usage = ai_agent._absorb_discarded_drafts(error.jaspen_usage, [draft])
    assert (usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]) == (7, 3, 10)
    assert [c["outcome"] for c in usage["component_usages"]] == ["context_budget_interrupted"]
    assert usage["discarded_drafts"] == [draft]
    plain = {"input_tokens": 1}
    assert ai_agent._absorb_discarded_drafts(plain, []) is plain


@pytest.mark.parametrize("stream,provider", BOTH)
def test_finish_reply_closes_with_only_visible_choice_fields(client, app, db, team, monkeypatch, stream, provider):
    from app.decision_capture import choice_answer_context, choice_block_payload, parse_choice_block

    _routes(monkeypatch, provider)
    declaration = {
        "question": "Which outcome matters most?",
        "options": [{"label": "Reliability", "description": "Keep service steady"},
                    {"label": "Cash flow", "exclusive": True}],
        "allow_text": True, "allow_multi": True,
        "rubric_requirement": "none", "needs_criteria": False,
        "figures": [],
    }
    calls = _install_reply_rounds(monkeypatch, [(PROSE, [("finish_reply", declaration)])])
    thread_id, payload = _start(client, app, team["owner"], stream=stream)
    assert len(calls) == 1
    assert payload["reply"].startswith(PROSE)
    block = choice_block_payload(payload["reply"])
    assert block == {key: declaration[key] for key in ("question", "options", "allow_text", "allow_multi")}
    assert parse_choice_block(payload["reply"])["options"][1] == {"label": "Cash flow", "exclusive": True}
    assert not _cards(payload)
    history = UserSession.query.filter_by(session_id=thread_id).one().payload["chat_history"]
    assert any(m.get("content") == payload["reply"] for m in history)
    assert "finish_reply" not in json.dumps(payload)
    assert choice_answer_context(history, "Cash flow")["selected"] == ["Cash flow"]
    calls = _install_reply_rounds(monkeypatch, [
        ("Cash flow is the priority.", [("finish_reply", {**declaration, "options": []})]),
    ])
    response = client.post("/api/v1/ai-agent/conversation/continue" + ("?stream=1" if stream else ""),
                           headers=tools._headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "Cash flow"})
    events = _sse_events(response) if stream else []
    later = events[-1] if stream else response.get_json()
    assert len(calls) == 1 and later["reply"] == "Cash flow is the priority."
    if stream:
        assert "".join(e.get("text") or "" for e in events if e.get("type") == "delta") == later["reply"]


@pytest.mark.parametrize("stream,provider", BOTH)
def test_finish_reply_criteria_still_get_one_correction(client, app, db, team, monkeypatch, stream, provider):
    _routes(monkeypatch, provider)
    declaration = {"question": "", "options": [], "allow_text": True, "allow_multi": False,
                   "rubric_requirement": "none", "needs_criteria": True, "figures": []}
    calls = _install_reply_rounds(monkeypatch, [(PROSE, [("finish_reply", declaration)])] * 2)
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert len(calls) == 2
    assert len(_cards(payload)) == 1
    assert payload["reply"] == PROSE


@pytest.mark.parametrize("stream,provider", BOTH)
def test_finish_reply_with_display_only_rubric_preserves_the_one_call_exit(
    client, app, db, team, monkeypatch, stream, provider,
):
    _routes(monkeypatch, provider)
    declaration = {"question": "Continue?", "options": [{"label": "Review evidence"}],
                   "allow_text": True, "allow_multi": False,
                   "rubric_requirement": "existing", "needs_criteria": True, "figures": []}
    _install_reply_rounds(monkeypatch, [("", [("set_scoring_rubric", RUBRIC_CRITERIA)]), (PROSE, [])])
    thread_id, _payload = _start(client, app, team["owner"], stream=stream)
    calls = _install_reply_rounds(monkeypatch, [(PROSE, [
        ("show_scoring_rubric", {}), ("finish_reply", declaration),
    ])])
    response = client.post("/api/v1/ai-agent/conversation/continue" + ("?stream=1" if stream else ""),
                           headers=tools._headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "Show the rubric again"})
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert len(calls) == 1
    assert payload["reply"].startswith(PROSE)
    assert "Review evidence" in payload["reply"]
    assert "finish_reply" not in json.dumps(payload)
    assert "rubric_requirement" not in payload["reply"]
