"""A clear request to score starts scoring, and a message that stops for credits says so (Dec 28 2026).

A real test: the criteria were approved with the button, then the user wrote "Those criteria look right. Please
score all three options." The AI recorded the approval again (nothing changed), then asked to score. Scoring was
refused as "approval only", the next AI call could not be paid for, and because the repeated approval counted as
saved work the user got an empty reply, "This reply didn't finish" with a Retry, and a charge.

Scripted providers only. The modern billing cases run the real provider adapter, call checks and ledger.
"""

import json
import uuid
from types import SimpleNamespace

import pytest

from app import db as _db
from app.ai_providers import anthropic as anthropic_provider
from app.billing_ai_operations import OperationCreditLimitError
from app.models import AIOperation, UsageEvent
from app.models_billing_phase12 import AIAbsorbedUsage
from tests.journeys import test_turn_project_tools as tools
from tests.journeys.test_calculator_conversation import SUM, _stored, _tool_results
from tests.journeys.test_conversation_turn_lifecycle import _settle_meter, _sse_events
from tests.journeys.test_first_reply_delivery import BOTH, _routes
from tests.journeys.test_free_session_blockers import _install_reply_rounds
from tests.journeys.test_rubric_direct_actions import _approve_url, _seed, _version
from tests.journeys.test_turn_project_tools import (  # noqa: F401  (fixtures)
    _disable_rate_limiting_for_this_file, team,
)
from tests.test_billing_i4_journeys import _operations, _spendable, modern  # noqa: F401  (fixture)

CONTINUE_URL = tools.CONTINUE_URL
REGENERATE_URL = "/api/v1/ai-agent/conversation/regenerate"
MODEL = "claude-sonnet-5"
MESSAGE = "Those criteria look right. Please score all three options."
APPROVES, ASKS = "Those criteria look right.", "Please score all three options."
OPTIONS = [{"name": "Current role"}, {"name": "Hybrid role"}, {"name": "Remote role"}]
CREDITS = ("This request needs at least 195.4 credits of thinking power, and you have 139.9 left. "
           "Add credits, upgrade, or wait for your reset.")
UNFINISHED = "This reply didn't finish"
STREAMS = pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])


def _stop():
    return OperationCreditLimitError("stop", required_credits=195_441, available_credits=139_876)


def _approve(version, quote=MESSAGE):
    return "approve_presented_rubric", {"version": version, "user_request_quote": quote}


def _request(tool, **quote):
    if tool == "queue_scorecards":
        return tool, {"ideas": OPTIONS, **quote}
    return tool, {"name": "Remote role", "idea_description": "Remote role", **quote}


def _send(client, headers, thread_id, message, stream, url=CONTINUE_URL):
    """(HTTP status, last payload) for one message."""
    response = client.post(url + ("?stream=1" if stream else ""), headers=headers,
                           json={"thread_id": thread_id, "message": message})
    return response.status_code, (_sse_events(response)[-1] if stream else response.get_json())


def _statuses(messages):
    return [m["artifact"]["data"] for m in messages if (m.get("artifact") or {}).get("type") == "status"]


@pytest.fixture
def scoring(monkeypatch):
    from tests.test_decision_flow_stabilization import modules
    strategy, _agent = modules()
    monkeypatch.setattr(strategy, "get_llm_client", lambda: object())
    monkeypatch.setattr(strategy, "_generate_jaspen_scorecard", lambda *_a, **_k: (
        {"jaspen_score": 61, "dimensions": {"value": {"score": 61, "confidence": "medium"}}},
        {"provider": "test", "model": MODEL, "input_tokens": 1, "output_tokens": 1}))


@pytest.fixture
def project(client, app, team):
    """A project whose criteria are shown; ``approved()`` approves them with the button."""
    thread_id = _seed(team)
    headers = tools._headers(app, team["owner"])

    def approved():
        response = client.post(_approve_url(thread_id), headers=headers, json={"version": _version(thread_id)})
        assert response.status_code == 200
        return _version(thread_id)

    _settle_meter(team["owner"])
    return SimpleNamespace(thread_id=thread_id, headers=headers, approved=approved)


def _started(tool, thread_id, payload):
    result = [a["result"] for a in payload["actions"] if a["tool"] == tool][-1]
    assert result["ok"], result
    if tool == "queue_scorecards":
        assert [item["name"] for item in _stored(thread_id)["scorecard_queue"]] == [o["name"] for o in OPTIONS]
    return True


# ── Scoring starts when the user asks ──

@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("tool", ["queue_scorecards", "generate_scorecard"])
def test_criteria_approved_earlier_never_block_the_request_to_score(
    client, db, monkeypatch, project, scoring, tool, stream, provider,
):
    """The recorded sequence: the AI repeats the approval, calculates, then scores without quoting the request."""
    version = project.approved()
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [
        ("", [_approve(version)]), ("", [("calculate", SUM)]), ("", [_request(tool)]), ("Scoring now.", [])])
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    assert status == 200 and len(calls) == 4 and payload["reply"] == "Scoring now."
    assert payload["actions"][0]["result"]["already_approved"] is True
    assert _started(tool, project.thread_id, payload)


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("tool", ["queue_scorecards", "generate_scorecard"])
def test_one_message_can_approve_and_ask_to_score(
    client, db, monkeypatch, project, scoring, tool, stream, provider,
):
    """Left unstated, the request is refused with exactly what to send; stated, scoring starts in the same reply."""
    version = _version(project.thread_id)
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [
        ("", [_approve(version, APPROVES), _request(tool)]),
        ("", [_request(tool, user_request_quote=ASKS)]), ("Scoring now.", [])])
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    refusal = _tool_results(calls[1])[1]  # after the approval
    assert refusal["code"] == "rubric_approval_only"
    assert tool in refusal["error"] and "user_request_quote" in refusal["error"]
    assert status == 200 and _started(tool, project.thread_id, payload)
    assert _stored(project.thread_id)["scoring_rubric"]["approval_status"] == "approved"


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("tool", ["queue_scorecards", "generate_scorecard"])
def test_approval_alone_does_not_start_scoring(client, db, monkeypatch, project, scoring, tool, stream, provider):
    version = _version(project.thread_id)
    _routes(monkeypatch, provider)
    _install_reply_rounds(monkeypatch, [
        ("", [_approve(version, "Those criteria look right")]), ("", [_request(tool, user_request_quote="")]),
        ("Say the word and I will score them.", [])])
    status, payload = _send(client, project.headers, project.thread_id, "Those criteria look right.", stream)
    assert status == 200 and payload["reply"] == "Say the word and I will score them."
    assert payload["actions"][-1]["result"]["code"] == "rubric_approval_only"
    assert not _stored(project.thread_id).get("scorecard_queue")


def test_an_unfinished_criteria_step_says_what_went_wrong(client, db, monkeypatch, project):
    _routes(monkeypatch, "anthropic")
    calls = _install_reply_rounds(monkeypatch, [
        ("", [("approve_presented_rubric", {"version": "old", "user_request_quote": APPROVES}),
              _request("queue_scorecards", user_request_quote=ASKS)]), ("Please review the criteria.", [])])
    _send(client, project.headers, project.thread_id, MESSAGE, False)
    changed, refusal = _tool_results(calls[1])
    assert (changed["code"], refusal["code"]) == ("rubric_changed", "rubric_change_pending")
    assert changed["error"] in refusal["error"]


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("tool", ["queue_scorecards", "generate_scorecard"])
@pytest.mark.parametrize("one_step", [False, True], ids=["after-refusal", "one-step"])
def test_repeating_the_approval_does_not_turn_it_into_a_request_to_score(
    client, db, monkeypatch, project, scoring, tool, stream, provider, one_step,
):
    """The real approval earlier in the message still counts after a repeat that changed nothing."""
    approve, score = _approve(_version(project.thread_id), APPROVES), _request(tool, user_request_quote="")
    _routes(monkeypatch, provider)
    _install_reply_rounds(monkeypatch, [
        *([("", [approve, approve, score])] if one_step else [("", [approve, score]), ("", [approve, score])]),
        ("Say the word and I will score them.", [])])
    status, payload = _send(client, project.headers, project.thread_id, APPROVES, stream)
    assert status == 200 and payload["reply"] == "Say the word and I will score them."
    codes = [a["result"].get("code") for a in payload["actions"] if a["tool"] == tool]
    assert set(codes) == {"rubric_approval_only"}
    assert not _stored(project.thread_id).get("scorecard_queue")


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("tool", ["queue_scorecards", "generate_scorecard"])
@pytest.mark.parametrize("version,quote,code", [
    ("old", MESSAGE, "rubric_changed"), (None, "the user approved it", "rubric_approval_quote_required"),
], ids=["old-version", "misquoted"])
def test_a_failed_repeat_approval_never_blocks_approved_criteria(
    client, db, monkeypatch, project, scoring, tool, stream, provider, version, quote, code,
):
    current = project.approved()
    _routes(monkeypatch, provider)
    _install_reply_rounds(monkeypatch, [
        ("", [_approve(version or current, quote)]), ("", [_request(tool, user_request_quote=ASKS)]),
        ("Scoring now.", [])])
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    assert status == 200 and payload["actions"][0]["result"]["code"] == code
    assert _started(tool, project.thread_id, payload)
    assert _version(project.thread_id) == current


def test_a_failed_repeat_approval_without_a_request_says_how_to_state_one(client, db, monkeypatch, project):
    project.approved()
    _routes(monkeypatch, "anthropic")
    calls = _install_reply_rounds(monkeypatch, [
        ("", [_approve("old"), _request("queue_scorecards")]),
        ("", [_request("queue_scorecards", user_request_quote=ASKS)]), ("Scoring now.", [])])
    _status, payload = _send(client, project.headers, project.thread_id, MESSAGE, False)
    refusal = _tool_results(calls[1])[1]
    assert refusal["code"] == "rubric_approval_only" and "user_request_quote" in refusal["error"]
    assert _started("queue_scorecards", project.thread_id, payload)


REVISION = "set_scoring_rubric", {"criteria_source": "jaspen", "criteria": [
    {"label": "Speed", "weight": 50}, {"label": "Cost", "weight": 50}]}
BROKEN_REVISION = "set_scoring_rubric", {"criteria_source": "jaspen", "criteria": []}


@pytest.mark.parametrize("change,repeat,code", [
    (BROKEN_REVISION, None, "rubric_change_pending"),
    (BROKEN_REVISION, "same", "rubric_change_pending"),
    (BROKEN_REVISION, "old", "rubric_change_pending"),
    (REVISION, None, "rubric_approval_required"),
    (REVISION, "old", "rubric_change_pending"),
])
def test_an_unfinished_change_to_approved_criteria_still_blocks_scoring(
    client, db, monkeypatch, project, scoring, change, repeat, code,
):
    current = project.approved()
    _routes(monkeypatch, "anthropic")
    steps = [change, *([_approve(current if repeat == "same" else "old")] if repeat else []),
             _request("queue_scorecards", user_request_quote=ASKS)]
    _install_reply_rounds(monkeypatch, [("", steps), ("Please review the criteria.", [])])
    _status, payload = _send(client, project.headers, project.thread_id, MESSAGE, False)
    assert payload["actions"][-1]["result"]["code"] == code
    assert not _stored(project.thread_id).get("scorecard_queue")


# ── A message that stops for credits ──

def _assert_saved_credit_answer(thread_id):
    """After a reload the conversation shows the message once and the credit answer, with no Retry."""
    history = _stored(thread_id)["chat_history"]
    assert [m["content"] for m in history if m["role"] == "user"].count(MESSAGE) == 1
    [status] = _statuses(history)
    assert status["message"] == CREDITS and not status.get("retry_message")
    assert history[-1]["artifact"]["data"] == status


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_stop_after_a_step_that_changed_nothing_is_not_charged(
    client, db, team, monkeypatch, project, stream, provider,
):
    version = project.approved()
    _routes(monkeypatch, provider, model=MODEL)
    before = tools._balance(team["owner"])
    calls = _install_reply_rounds(monkeypatch, [
        ("", [_approve(version)]), ("", [("calculate", SUM)]), _stop()])
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    assert len(calls) == 3 and status == (200 if stream else 402)
    assert (payload["code"], payload["error"]) == ("insufficient_credits", CREDITS)
    assert "retryable" not in payload and "action" not in payload
    _assert_saved_credit_answer(project.thread_id)
    assert tools._balance(team["owner"]) == before
    assert [e.credits_charged for e in UsageEvent.query.filter_by(thread_id=project.thread_id)] == [0]
    assert [o.status for o in AIOperation.query.filter_by(thread_id=project.thread_id)] == ["failed"]


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("words", ["", "I approved the criteria."], ids=["silent", "words"])
def test_a_stop_after_a_saved_change_keeps_the_change_and_gives_the_credit_answer(
    client, db, monkeypatch, project, stream, provider, words,
):
    _routes(monkeypatch, provider)
    _install_reply_rounds(monkeypatch, [(words, [_approve(_version(project.thread_id), APPROVES)]), _stop()])
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    assert status == 200 and payload["reply"] == words
    [card] = _statuses(payload["artifact_messages"])
    assert card["message"] == CREDITS and not card.get("retry_message")
    assert UNFINISHED not in json.dumps(payload)
    assert _stored(project.thread_id)["scoring_rubric"]["approval_status"] == "approved"
    _assert_saved_credit_answer(project.thread_id)


@STREAMS
def test_sending_the_message_again_after_adding_credits_keeps_one_copy(client, db, monkeypatch, project, stream):
    version = project.approved()
    _routes(monkeypatch, "anthropic")
    _install_reply_rounds(monkeypatch, [
        ("", [_approve(version)]), _stop(), ("", [_request("queue_scorecards", user_request_quote=ASKS)]),
        ("Scoring now.", [])])
    _send(client, project.headers, project.thread_id, MESSAGE, stream)
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    history = _stored(project.thread_id)["chat_history"]
    assert status == 200 and payload["reply"] == "Scoring now."
    assert [m["content"] for m in history if m["role"] == "user"].count(MESSAGE) == 1
    assert _statuses(history) == []


def test_a_scoring_step_refused_for_credits_offers_no_retry(client, db, monkeypatch, project):
    from app.billing_runtime_ai import ModernOperationRefused
    from app.routes import ai_agent
    project.approved()
    _routes(monkeypatch, "anthropic")
    _install_reply_rounds(monkeypatch, [("", [_request("generate_scorecard", user_request_quote=ASKS)])])
    monkeypatch.setattr(ai_agent, "_execute_mutation_tool", lambda *_a, **_k: (_ for _ in ()).throw(
        ModernOperationRefused("credit_exhausted", required_credits=195_441, available_credits=139_876)))
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, False)
    assert status == 200 and payload["code"] == "insufficient_credits"
    assert payload["retryable"] is False and "action" not in payload
    _assert_saved_credit_answer(project.thread_id)


@pytest.mark.parametrize("stream,provider", BOTH)
def test_an_outage_after_a_step_that_changed_nothing_uses_the_other_provider(
    client, db, team, monkeypatch, project, stream, provider,
):
    version = project.approved()
    other = {"anthropic": "gemini", "gemini": "anthropic"}[provider]
    _routes(monkeypatch, provider, other)
    calls = _install_reply_rounds(monkeypatch, [
        ("", [_approve(version)]), RuntimeError("503 overloaded"), ("Here is where that leaves you.", [])])
    status, payload = _send(client, project.headers, project.thread_id, MESSAGE, stream)
    assert status == 200 and len(calls) == 3 and payload["reply"] == "Here is where that leaves you."


LOOKUP = "query_connector_data", {"connector_type": "snowflake", "table": "sales"}


@pytest.fixture
def connector(monkeypatch):
    from app.routes import ai_agent
    monkeypatch.setattr(ai_agent, "_execute_connector_query_tool", lambda *_a, **_k: {
        "ok": True, "tool": "query_connector_data",
        "artifact": ai_agent._data_table_card("snowflake", "sales", [{"region": "West"}], 1)})


def _charge(client, team, project, message, stream):
    before = tools._balance(team["owner"])
    status, payload = _send(client, project.headers, project.thread_id, message, stream)
    return status, payload, before - tools._balance(team["owner"])


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_lookup_is_not_a_saved_change(client, db, team, monkeypatch, project, connector, stream, provider):
    other = {"anthropic": "gemini", "gemini": "anthropic"}[provider]
    _routes(monkeypatch, provider, other, model=MODEL)
    read = ("", [LOOKUP])
    _install_reply_rounds(monkeypatch, [read, _stop()])
    status, payload, charged = _charge(client, team, project, MESSAGE, stream)
    assert status == (200 if stream else 402) and payload["code"] == "insufficient_credits" and charged == 0
    _assert_saved_credit_answer(project.thread_id)

    _install_reply_rounds(monkeypatch, [read, RuntimeError("503 overloaded"), ("The West leads.", [])])
    status, payload, charged = _charge(client, team, project, "Which region leads?", stream)
    assert status == 200 and payload["reply"] == "The West leads." and charged > 0  # the other provider answered

    _install_reply_rounds(monkeypatch, [read, ("The West leads.", [])])
    status, payload, charged = _charge(client, team, project, "And now?", stream)
    assert status == 200 and charged > 0 and not payload["undo_available"]
    assert [m["artifact"]["type"] for m in payload["artifact_messages"]].count("data_table") == 1


@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("failure", [_stop, lambda: RuntimeError("503 overloaded")], ids=["credits", "outage"])
def test_a_lookup_beside_a_real_save_changes_nothing_for_the_save(
    client, db, team, monkeypatch, project, connector, stream, provider, failure,
):
    """The save is kept, charged, can be undone, and is never run again by another provider."""
    other = {"anthropic": "gemini", "gemini": "anthropic"}[provider]
    _routes(monkeypatch, provider, other, model=MODEL)
    calls = _install_reply_rounds(monkeypatch, [("", [REVISION, LOOKUP]), failure()])
    status, payload, charged = _charge(client, team, project, "Weigh speed and cost equally.", stream)
    assert status == 200 and len(calls) == 2 and charged > 0 and payload["undo_available"] is True
    assert [c["label"] for c in _stored(project.thread_id)["scoring_rubric"]["criteria"]] == ["Speed", "Cost"]


def test_every_tool_that_saves_is_classified_as_one(app, team, monkeypatch):
    """A tool the AI is offered either saves (``_MUTATION_TOOLS``) or is one of these, which only read."""
    from app.routes import ai_agent
    monkeypatch.setattr(ai_agent, "_snowflake_allowlist", lambda *_a, **_k: ["sales"])
    with app.test_request_context():
        offered = {t["name"] for t in ai_agent._anthropic_tool_definitions(True, user_id=team["owner"].id)}
    reads = {"calculate", "finish_reply", "get_data_contract", "get_readiness_snapshot", "query_connector_data"}
    assert {name for name in offered if not ai_agent._is_mutation_tool(name)} <= reads


# ── The same on modern billing, with real call checks and the ledger ──

@pytest.fixture
def metered(monkeypatch, modern):  # noqa: F811
    """Scripted rounds whose calls go through the real adapter, each reporting ``tokens`` input tokens."""
    from app.routes import ai_agent

    def install(rounds, tokens):
        _routes(monkeypatch, "anthropic", model=MODEL)
        calls = _install_reply_rounds(monkeypatch, list(rounds))
        scripted = ai_agent._anthropic_message_create

        def create(_client, *, model_name, **kwargs):
            if "decision recorder" not in str(kwargs.get("system") or ""):
                usage = SimpleNamespace(input_tokens=tokens, output_tokens=7)
                provider = SimpleNamespace(create=lambda **_k: SimpleNamespace(
                    id="msg_1", usage=usage, content=[], stop_reason="end_turn"))
                anthropic_provider.message_create(
                    SimpleNamespace(messages=provider), candidates=[MODEL], max_tokens=500,
                    messages=[{"role": "user", "content": "q"}])
            return scripted(_client, model_name=model_name, **kwargs)

        monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
        return calls

    from app.routes.sessions import save_user_sessions
    from tests.journeys.test_rubric_direct_actions import RUBRIC
    payload = dict(_stored(modern["thread"]))
    payload["scoring_rubric"] = json.loads(json.dumps(RUBRIC))
    payload["chat_history"] = [*payload["chat_history"], {
        "role": "assistant", "content": "", "artifact": ai_agent._rubric_card(payload["scoring_rubric"])}]
    assert save_user_sessions(modern["owner"].id, {modern["thread"]: payload})
    return install


HEAVY = 140_000  # one call that costs more than the whole Free allowance


@STREAMS
def test_modern_a_stop_after_a_step_that_changed_nothing_is_absorbed(client, db, monkeypatch, modern, metered, stream):  # noqa: F811
    thread_id, headers = modern["thread"], modern["headers"]
    version = _version(thread_id)
    assert client.post(_approve_url(thread_id), headers=headers, json={"version": version}).status_code == 200
    before = _spendable(_db.session, modern["account"])
    calls = metered([("", [_approve(version)])], HEAVY)
    status, payload = _send(client, headers, thread_id, MESSAGE, stream)
    assert len(calls) == 1 and status == (200 if stream else 402)
    assert payload["code"] == "insufficient_credits" and "retryable" not in payload
    assert payload["error"].startswith("This request needs at least ")
    [status_card] = _statuses(_stored(thread_id)["chat_history"])
    assert status_card["message"] == payload["error"] and not status_card.get("retry_message")
    assert _spendable(_db.session, modern["account"]) == before
    [operation] = _operations(_db.session, modern["org"])
    assert (operation.delivery_status, operation.charged_credits) == ("undelivered", 0)
    assert _db.session.query(AIAbsorbedUsage).filter_by(operation_id=operation.operation_id).one().absorbed_credits > 0


@STREAMS
@pytest.mark.parametrize("ending,code", [(_stop, "insufficient_credits"),
                                         (lambda: RuntimeError("503 overloaded"), "analysis_unavailable")],
                         ids=["credits", "outage"])
def test_modern_a_lookup_without_an_answer_is_absorbed(
    client, db, monkeypatch, modern, metered, connector, stream, ending, code,  # noqa: F811
):
    before = _spendable(_db.session, modern["account"])
    metered([("", [LOOKUP]), ending()], 1000)
    _status, payload = _send(client, modern["headers"], modern["thread"], MESSAGE, stream)
    assert payload["code"] == code and _spendable(_db.session, modern["account"]) == before
    metered([("", [LOOKUP]), ("The West leads.", [])], 1000)
    _status, payload = _send(client, modern["headers"], modern["thread"], "Which region leads?", stream)
    assert payload["reply"] == "The West leads."
    assert _spendable(_db.session, modern["account"])[0] < before[0]  # a delivered answer is charged as before


@STREAMS
def test_modern_a_stop_after_a_saved_change_gives_the_credit_answer(client, db, monkeypatch, modern, metered, stream):  # noqa: F811
    thread_id, headers = modern["thread"], modern["headers"]
    metered([("", [_approve(_version(thread_id), APPROVES)])], HEAVY)
    status, payload = _send(client, headers, thread_id, MESSAGE, stream)
    assert status == 200 and UNFINISHED not in json.dumps(payload)
    [card] = _statuses(payload["artifact_messages"])
    assert card["message"].startswith("This request needs at least ") and not card.get("retry_message")
    stored = _stored(thread_id)
    assert stored["scoring_rubric"]["approval_status"] == "approved"
    assert _statuses(stored["chat_history"]) == [card]
    # Unchanged: the saved change is the delivered part of this message, so its call is charged.
    [operation] = _operations(_db.session, modern["org"])
    assert operation.delivery_status == "delivered" and operation.charged_credits > 0


@STREAMS
def test_modern_a_regenerated_reply_stopped_for_credits_says_so(client, db, monkeypatch, modern, stream):  # noqa: F811
    from tests.test_billing_i4_journeys import _script
    _script(monkeypatch, fail_with=_stop())
    before = _spendable(_db.session, modern["account"])
    from app.routes.sessions import save_user_sessions
    payload = dict(_stored(modern["thread"]))
    assert save_user_sessions(modern["owner"].id, {modern["thread"]: payload})
    status, payload = _send(client, modern["headers"], modern["thread"], "", stream, url=REGENERATE_URL)
    assert status == (200 if stream else 402), payload
    assert (payload["code"], payload["error"]) == ("insufficient_credits", CREDITS) and "retryable" not in payload
    assert _stored(modern["thread"])["chat_history"][-1]["content"] == "Answer"
    assert _spendable(_db.session, modern["account"]) == before
