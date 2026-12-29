"""The conversation with Jaspen doing the math: the AI's words arrive as written, calculations come from
``calculate``, and every message carries the current scorecards.

Scripted providers only. They show that Jaspen passes the request, the result and the words through correctly.
They cannot show that a real AI picks the right numbers, uses the calculator or repeats its result correctly.
"""

import json
import uuid

import pytest

from app import db as _db
from app.models import UserSession
from tests.journeys import test_turn_project_tools as tools
from tests.journeys.test_conversation_turn_lifecycle import _sse_events
from tests.journeys.test_first_reply_delivery import BOTH, PROSE, _billed, _cards, _routes, _start, stated
from tests.journeys.test_free_session_blockers import COMPLETE, RUBRIC_CRITERIA, _install_reply_rounds
from tests.journeys.test_turn_project_tools import (  # noqa: F401  (fixtures)
    _disable_rate_limiting_for_this_file, team,
)

WORDS = {
    "figures": "Most firms earn 18%. At $48M less $42M you keep $6M, or about 12.5% of the total.",
    "retirement": "A 401(k) match of 4% beats a $3,000 bonus in year 2.",
    "gates": "Option A passes its surety gate. Option B fails the deadline must-have.",
    "list": "The math so far (annual):\n\n- Hire: $123,500\n- Agency: $72K\n\n1. Compare cost.\n2. Compare speed.\n\n## Next step",
    "question": "You have 3 weeks. Can you hire both technicians within 30 days?",
}
SUM = {"inputs": [{"label": "Budget", "value": "300k"}, {"label": "Quote", "value": "$120,000"}],
       "steps": [{"label": "Left over", "operation": "subtract", "of": ["Budget", "Quote"]}]}
BROKEN = {"inputs": [{"label": "Budget", "value": "300k"}, {"label": "Weeks", "value": 0}],
          "steps": [{"label": "Weekly", "operation": "divide", "of": ["Budget", "Weeks"]}]}


def _continue(client, app, user, thread_id, message, *, stream):
    response = client.post(tools.CONTINUE_URL + ("?stream=1" if stream else ""), headers=tools._headers(app, user),
                           json={"thread_id": thread_id, "message": message})
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert response.status_code == 200, payload
    if stream:
        assert "".join(e.get("text") or "" for e in events if e.get("type") == "delta") == payload["reply"]
    return payload


def _stored(thread_id):
    _db.session.expire_all()
    return UserSession.query.filter_by(session_id=thread_id).one().payload


def _tool_results(call):
    """What the AI was sent back for its tool calls, from either provider's request."""
    results = []
    for message in call["messages"]:
        if message.get("role") == "tool":
            results.append(json.loads(message["content"]))
        elif isinstance(message.get("content"), list):
            results += [json.loads(block["content"]) for block in message["content"]
                        if isinstance(block, dict) and block.get("type") == "tool_result"]
    return results


def _tool_names(call):
    return {tool.get("name") or tool["function"]["name"] for tool in call["tools"]}


def _system(call):
    return str(call.get("system") or call["system_prompt"])


def _saved_scorecards(call):
    system = _system(call)
    at = system.index("[SCORED IDEAS IN THIS THREAD")
    return json.JSONDecoder().raw_decode(system[system.index("]\n", at) + 2:])[0]


# ── Words as written ──

@pytest.mark.parametrize("stream,provider", BOTH)
@pytest.mark.parametrize("words", WORDS.values(), ids=WORDS)
def test_the_ais_words_arrive_unchanged(client, app, db, team, monkeypatch, stream, provider, words):
    _routes(monkeypatch, provider)
    first, later = stated(words, False), "To add to that: " + words
    calls = _install_reply_rounds(monkeypatch, [(first, []), (later, [])])
    thread_id, payload = _start(client, app, team["owner"], stream=stream)
    assert payload["reply"] == first
    payload = _continue(client, app, team["owner"], thread_id, "Tell me more.", stream=stream)
    assert payload["reply"] == later
    assert len(calls) == 2  # neither message was sent back to be rewritten
    history = [m.get("content") for m in _stored(thread_id)["chat_history"] if m.get("role") == "assistant"]
    assert history == [first, later]


@pytest.mark.parametrize("stream,provider", BOTH)
def test_choices_arrive_with_their_figures(client, app, db, team, monkeypatch, stream, provider):
    from app.decision_capture import choice_block_payload

    _routes(monkeypatch, provider)
    declaration = {"question": "Is $50,000 enough for 3 years?", "allow_text": True, "allow_multi": False,
                   "options": [{"label": "Yes, $50K", "description": "Best when speed matters:"}, {"label": "Add 20%"}],
                   "rubric_requirement": "none", "needs_criteria": False}
    _install_reply_rounds(monkeypatch, [(PROSE + "\n\n## Next step", [("finish_reply", declaration)])])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert payload["reply"].startswith(PROSE + "\n\n## Next step\n\n[[choice]]")
    assert choice_block_payload(payload["reply"]) == {
        key: declaration[key] for key in ("question", "options", "allow_text", "allow_multi")}


# ── The calculator in a conversation ──

@pytest.mark.parametrize("stream,provider", BOTH)
def test_the_ai_gets_the_result_and_its_reply_is_delivered_unchanged(
    client, app, db, team, monkeypatch, stream, provider,
):
    _routes(monkeypatch, provider)
    closing = stated("That leaves $180,000 of your $300K.", False)
    calls = _install_reply_rounds(monkeypatch, [("I will check that.", [("calculate", SUM)]), (closing, [])])
    thread_id, payload = _start(client, app, team["owner"], stream=stream)

    assert len(calls) == 2 and all("calculate" in _tool_names(call) for call in calls)
    [result] = _tool_results(calls[1])
    assert result == {"ok": True, "results": [{
        "label": "Left over", "result": "180,000", "operation": "subtract",
        "inputs": [{"label": "Budget", "value": "300,000"}, {"label": "Quote", "value": "120,000"}]}]}
    assert payload["reply"] == "I will check that.\n\n" + closing
    # Nothing was saved or changed, so there is nothing to undo and nothing counts as a change.
    assert payload["mutations"] == [] and _cards(payload) == []
    stored = _stored(thread_id)
    assert not stored.get("scoring_rubric") and not stored.get("scorecard_queue")


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_calculation_error_reaches_the_ai_in_plain_words(client, app, db, team, monkeypatch, stream, provider):
    _routes(monkeypatch, provider)
    closing = stated("I need the number of weeks first.", False)
    calls = _install_reply_rounds(monkeypatch, [("", [("calculate", BROKEN), ("calculate", {"steps": "3 x 4"})]),
                                                (closing, [])])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    first, second = _tool_results(calls[1])
    assert first == {"ok": False, "code": "calculation_error",
                     "error": "Weekly cannot be worked out: it divides by zero."}
    assert second["code"] == "calculation_error"
    assert payload["reply"] == closing


@pytest.mark.parametrize("stream,provider", BOTH)
def test_calculating_beside_saved_criteria_takes_no_extra_call(client, app, db, team, monkeypatch, stream, provider):
    _routes(monkeypatch, provider)
    saves = ("set_scoring_rubric", RUBRIC_CRITERIA)
    replies, cards = [], []
    for requests in ([saves], [saves, ("calculate", SUM)], [saves, ("calculate", BROKEN)]):
        calls = _install_reply_rounds(monkeypatch, [("I saved your criteria.", requests), (PROSE, [])])
        _thread, payload = _start(client, app, team["owner"], stream=stream)
        assert len(calls) == 2
        assert [m["tool"] for m in payload["mutations"]] == ["set_scoring_rubric"]
        replies.append(payload["reply"])
        cards.append(len(_cards(payload)))
    assert replies == ["I saved your criteria.\n\n" + PROSE] * 3 and cards == [1, 1, 1]


@pytest.mark.parametrize("stream,provider", BOTH)
def test_the_calculator_works_while_criteria_are_being_corrected(client, app, db, team, monkeypatch, stream, provider):
    _routes(monkeypatch, provider)
    calls = _install_reply_rounds(monkeypatch, [
        (PROSE, []), ("", [("calculate", SUM)]), ("", [("set_scoring_rubric", RUBRIC_CRITERIA)]), (PROSE, [])])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert len(calls) == 4 and _tool_results(calls[2])[0]["ok"] is True
    [card] = _cards(payload)
    assert [c["label"] for c in card["criteria"]] == ["Margin", "Reliability", "Cash flow"]
    assert payload["reply"] == PROSE


@pytest.mark.parametrize("plan", ["free", "essential"])
@pytest.mark.parametrize("stream,provider", BOTH)
def test_only_the_real_extra_step_is_charged(client, app, db, team, monkeypatch, plan, stream, provider):
    bill = lambda rounds: _billed(client, app, db, team, monkeypatch, rounds,  # noqa: E731
                                  plan=plan, stream=stream, providers=(provider,))
    closing = (stated(PROSE, False), [])
    saves = ("", [("set_option_attributes", COMPLETE)])
    alone, beside = bill([saves, closing]), bill([("", [*saves[1], ("calculate", SUM)]), closing])
    assert (beside["charged"], beside["tokens"], beside["calls"]) == (alone["charged"], alone["tokens"], 2)
    direct, separate = bill([closing]), bill([("", [("calculate", SUM)]), closing])
    assert (direct["calls"], separate["calls"]) == (1, 2)
    assert separate["tokens"] == 2 * direct["tokens"]  # both real calls, and nothing else
    assert separate["tokens"] == alone["tokens"] and separate["charged"] == alone["charged"]


@pytest.mark.parametrize("stream,provider", BOTH)
def test_a_calculation_alone_is_not_saved_work_when_the_provider_fails(
    client, app, db, team, monkeypatch, stream, provider,
):
    """The next provider answers, as it does for any turn that saved nothing."""
    other = {"anthropic": "gemini", "gemini": "anthropic"}[provider]
    _routes(monkeypatch, provider, other)
    closing = stated(PROSE, False)
    calls = _install_reply_rounds(monkeypatch, [
        ("", [("calculate", SUM)]), RuntimeError("503 overloaded"), (closing, [])])
    _thread, payload = _start(client, app, team["owner"], stream=stream)
    assert len(calls) == 3 and payload["reply"] == closing


def test_a_calculation_is_not_an_answer_by_itself():
    from app.routes import ai_agent
    done = {"tool": "calculate", "result": {"ok": True, "results": []}}
    assert ai_agent._unusable_conversation_reply("", [done])


def test_the_calculator_needs_no_plan_approval_or_scoring_allowance(app):
    from app.decision_metrics import CALCULATE
    from app.routes import ai_agent

    with app.test_request_context():
        for plan in ("free", "essential", "team", "business", "enterprise"):
            for can_change in (False, True):
                names = [t["name"] for t in ai_agent._tools_for_stage(ai_agent._anthropic_tool_definitions(
                    enable_mutation_tools=can_change, plan_key=plan), {})]
                assert names.count(CALCULATE) == 1
        for used in (0, 1, 50):
            result, after = ai_agent._execute_local_tool(
                CALCULATE, SUM, readiness={}, user=None, user_id=None, thread_id=None, user_turn_count=1,
                mutations_this_turn=used, session={})
            assert result["ok"] and after == used


# ── A whole decision ──

OPTIONS = ["Keep the partner", "Open a depot", "Lease a site"]
CRITERIA = [{"label": "Yearly cost", "weight": 60}, {"label": "Reliability", "weight": 40},
            {"label": "Live by June", "gate": True, "gate_rule": "Can start by June"}]
FACTS = "Every site has a signed quote within our yearly budget and a steady service record."
LATE = "No site can start by June."


@pytest.mark.parametrize("stream,provider", BOTH)
def test_later_messages_carry_the_current_scorecards(client, app, db, team, monkeypatch, stream, provider):
    from app.routes import strategy

    owner = team["owner"]
    _routes(monkeypatch, provider)
    say = lambda message, rounds: (_install_reply_rounds(monkeypatch, rounds),  # noqa: E731
                                   _continue(client, app, owner, thread_id, message, stream=stream))
    scores = iter([(60, 70), (50, 90), (80, 40), (90, 90), (20, 70)])

    def judged(_messages, **_kwargs):
        cost, reliability = next(scores)
        return json.dumps({
            "dimensions": {
                "yearly_cost": {"score": cost, "confidence": "medium", "source": "user", "evidence": [FACTS],
                                "rationale": "The quote is within the budget."},
                "reliability": {"score": reliability, "confidence": "medium", "source": "user", "evidence": [FACTS],
                                "rationale": "Service has been steady."}},
            "gates": [{"key": "live_by_june", "status": "fail", "source": "user", "confidence": "high",
                       "evidence": [LATE]}],
            "assumptions": ["Demand stays level."],
        }), {"provider": "scripted", "input_tokens": 20, "output_tokens": 10, "total_tokens": 30}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", judged)

    def score(names):
        cards = []
        for name in names:
            result = client.post(f"/api/v1/strategy/threads/{thread_id}/score-next",
                                 headers=tools._headers(app, owner), json={"name": name})
            assert result.status_code == 200 and result.get_json().get("scorecard"), result.get_json()
            cards.append(result.get_json()["scorecard"])
        return cards

    def queue(message, names):
        _calls, payload = say(message, [("", [("queue_scorecards", {
            "ideas": [{"name": name} for name in names], "user_request_quote": message.rstrip(".")})]), ("Queued.", [])])
        assert payload["actions"][0]["result"]["ok"], payload["actions"]
        return score(names)

    # Opening, then a change to the criteria, then approval.
    _install_reply_rounds(monkeypatch, [(PROSE, [("set_scoring_rubric", RUBRIC_CRITERIA)]), ("Which matters most?", [])])
    thread_id, payload = _start(client, app, owner, stream=stream)
    assert len(_cards(payload)) == 1
    _calls, payload = say("Use yearly cost and reliability, and it must be live by June. " + FACTS + " " + LATE, [
        ("", [("set_scoring_rubric", {"criteria": CRITERIA, "criteria_source": "jaspen"})]), ("Updated.", [])])
    version = _cards(payload)[-1]["version"]
    approved = client.post(f"/api/v1/ai-agent/threads/{thread_id}/rubric/approve",
                           headers=tools._headers(app, owner), json={"version": version})
    assert approved.get_json()["approved"] is True

    cards = queue("Score all three options.", OPTIONS)
    assert len({c["jaspen_score"] for c in cards}) == 3

    # A later question: the AI has the current weights, scores, confidence, must-haves and assumptions.
    words = "Keep the partner scored 64 and Open a depot scored 45. Open a depot fails its June must-have."
    calls, payload = say("How do they compare, and which miss a must-have?", [(words, [])])
    assert payload["reply"] == words
    saved = _saved_scorecards(calls[0])
    assert set(saved) == {"current"}
    assert {c["name"]: c["jaspen_score"] for c in saved["current"]} == {c["name"]: c["jaspen_score"] for c in cards}
    first = next(c for c in saved["current"] if c["id"] == cards[0]["id"])
    assert {c["label"]: (c["weight"], c["score"], c["confidence"], c["rationale"]) for c in first["criteria"]} == {
        c["label"]: (cards[0]["scoring_weights"][key], c["score"], c["confidence"], c["rationale"])
        for key, c in cards[0]["dimensions"].items()}
    assert [c["weight"] for c in first["criteria"]] == [0.6, 0.4]
    assert [(g["label"], g["status"]) for g in first["gates"]] == [
        (g["label"], g["status"]) for g in cards[0]["gates"]] and first["gates"]
    assert first["assumptions"] and first["data_confidence"] == cards[0]["data_confidence"]

    # A new option joins the current ones on the next message.
    [added] = queue("Score a shared site too.", ["Share a site"])
    calls, _payload = say("Where are we now?", [("Four options are scored.", [])])
    saved = _saved_scorecards(calls[0])
    assert [c["name"] for c in saved["current"]] == [*[c["name"] for c in cards], added["name"]]
    assert saved["current"][-1]["jaspen_score"] == added["jaspen_score"]


def test_only_the_latest_card_of_an_option_is_current(app):
    from app.context_budget import _compact_structured_system_context
    from app.routes import ai_agent

    def card(card_id, option, score):
        return {"id": card_id, "option_key": option, "name": option.title(), "jaspen_score": score,
                "dimensions": {"fit": {"label": "Fit", "score": score, "evidence_references": [{"excerpt": "long " * 50}]}},
                "scoring_weights": {"fit": 1.0}, "gates": [{"key": "g", "label": "Bonded", "status": "pass"}]}

    session = {"result": {**card("a1", "alpha", 41), "scorecard_snapshots": [
        card("b1", "beta", 52), card("a2", "alpha", 73)]}}
    block = ai_agent._scorecard_content_prompt_suffix(session, {})
    saved = _saved_scorecards({"system": block})
    assert [(c["id"], c["jaspen_score"]) for c in saved["current"]] == [("a2", 73), ("b1", 52)]
    assert saved["earlier_versions"] == ["Alpha: 41/100 (id a1)"]
    assert "long long" not in block
    # The context budget still recognizes the block, and has nothing left to squeeze out of it.
    compacted, _ids = _compact_structured_system_context(block)
    assert _saved_scorecards({"system": compacted}) == saved and len(compacted) == len(block)


def test_the_instructions_send_every_calculation_to_jaspen():
    from app.reply_contract import FINISH_REPLY_TOOL
    from app.routes import ai_agent

    text = ai_agent._SYSTEM_PROMPT_PREFIX
    assert "calling calculate" in text and "never do arithmetic yourself" in text
    for removed in ("Quantify whenever possible", "Declare each figure", "Financial impact range", "58 to 75+"):
        assert removed not in text
    assert "Redirect only conversation that is not a decision at all" in text  # the topic rule stays
    assert "figures" not in FINISH_REPLY_TOOL["input_schema"]["properties"]
    assert "figures" not in FINISH_REPLY_TOOL["input_schema"]["required"]
