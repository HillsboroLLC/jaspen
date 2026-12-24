"""The conversation request carries only what can act at the decision's stage (Dec 3 2026 efficiency work).

Before a decision has a scorecard, the instructions and tools for editing a scorecard, its presentation and
its execution plan cannot do anything, so they are left out; they return, word for word, once a scorecard
exists (or the member is in the Workspace). A scoring step refused for credits ends the turn with the same
plain answer as a refused request instead of another AI round.
"""

import json
import uuid

from app import db as _db
from app.models import UserSession
from tests.journeys import test_turn_project_tools as tools
from tests.journeys.test_turn_project_tools import (  # noqa: F401  (fixtures)
    _disable_rate_limiting_for_this_file, _headers, _seed_project, team,
)

CONTINUE_URL = "/api/v1/ai-agent/conversation/continue"


def _ai():
    from app.routes import ai_agent
    return ai_agent
EDITING = "EDITING THE OPEN SCORECARD"
EXECUTION = "The workspace includes an Execution tab"
DATA = "DATA ANALYSIS MANDATE"
CORE = ("FIRST-TURN DECISION CONTRACT", "CUSTOM SCORING RUBRIC", "IMPORTANT RULES", "SCORING & CONFIDENCE")


class _Capture:
    def __init__(self, rounds=None):
        self.requests = []
        self.rounds = list(rounds or [])

    def create(self, client, *, model_name, stream=False, strict_model=False, **kwargs):
        assert not stream
        if "decision recorder" in str(kwargs.get("system") or ""):
            return tools._response([tools._text_block("")]), model_name
        self.requests.append(kwargs)
        if self.rounds:
            blocks = [tools._text_block("Scoring it now.")]
            blocks += [tools._tool_block(name, tool_input, f"toolu_{len(self.requests)}_{i}")
                       for i, (name, tool_input) in enumerate(self.rounds.pop(0))]
            return tools._response(blocks, "tool_use"), model_name
        return tools._response([tools._text_block("Noted.")]), model_name


def _install(monkeypatch, rounds=None):
    capture = _Capture(rounds)
    tools._install_scripted_model(monkeypatch, [])
    monkeypatch.setattr(_ai(), "_anthropic_message_create", capture.create)
    return capture


def _seed(team, *, scored=False, rubric=None):
    thread_id = f"t-stage-{uuid.uuid4().hex[:8]}"
    _seed_project(team["owner"], team["org"], thread_id, rubric=rubric)
    if scored:
        from app.routes.sessions import save_user_sessions
        row = UserSession.query.filter_by(session_id=thread_id).one()
        payload = json.loads(json.dumps(row.payload))
        payload["result"] = {"id": "sc-1", "name": "Bid", "jaspen_score": 61}
        assert save_user_sessions(team["owner"].id, {thread_id: payload})
    return thread_id


def _send(client, app, team, thread_id, message="What do you think?", view_context=None):
    body = {"thread_id": thread_id, "message": message}
    if view_context:
        body["view_context"] = view_context
    response = client.post(CONTINUE_URL, headers=_headers(app, team["owner"]), json=body)
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _tool_names(request):
    return {tool["name"] for tool in request["tools"]}


def test_before_a_scorecard_the_request_leaves_out_what_cannot_act(client, app, db, team, monkeypatch):
    capture = _install(monkeypatch)
    _send(client, app, team, _seed(team))

    request = capture.requests[0]
    assert not (_tool_names(request) & _ai()._SCORED_STAGE_TOOLS)
    assert {"generate_scorecard", "set_scoring_rubric", "show_scoring_rubric", "queue_scorecards"} <= _tool_names(request)
    assert not {"confirm_decision_kit_change", "cancel_decision_kit_change"} & _tool_names(request)
    system = request["system"]
    assert EDITING not in system and EXECUTION not in system and DATA not in system
    assert all(part in system for part in CORE)


def test_once_scored_every_instruction_and_tool_returns_word_for_word(client, app, db, team, monkeypatch):
    capture = _install(monkeypatch)
    _send(client, app, team, _seed(team, scored=True))

    request = capture.requests[0]
    assert _ai()._SCORED_STAGE_TOOLS <= _tool_names(request)
    # Every instruction but the connector-data one (no connector here), in the original order.
    assert _ai()._system_prompt_prefix({"scored": True}) in request["system"]
    assert EDITING in request["system"] and EXECUTION in request["system"]


def test_the_workspace_keeps_the_editing_instructions(client, app, db, team, monkeypatch):
    capture = _install(monkeypatch)
    _send(client, app, team, _seed(team), view_context={"surface": "workspace"})
    system = capture.requests[0]["system"]
    assert EDITING in system and EXECUTION in system


def test_the_full_instructions_are_every_part_unchanged():
    segments = _ai()._PROMPT_SEGMENTS
    assert _ai()._SYSTEM_PROMPT_PREFIX == "".join(text for _part, text in segments)
    assert {part for part, _text in segments} == {"core", "data", "editing", "execution"}
    assert _ai()._system_prompt_prefix(None) == _ai()._SYSTEM_PROMPT_PREFIX
    everything = {"scored": True, "workspace": True, "data": True}
    assert _ai()._system_prompt_prefix(everything) == _ai()._SYSTEM_PROMPT_PREFIX
    early = _ai()._system_prompt_prefix({})
    assert early.startswith("<system_instructions>\n") and early.endswith("</system_instructions>\n")
    assert early == "".join(text for part, text in segments if part == "core")
    assert len(early) < len(_ai()._SYSTEM_PROMPT_PREFIX) * 0.85


def test_kit_change_tools_follow_the_kit_state():
    names = [{"name": n} for n in ("request_decision_kit_change", "confirm_decision_kit_change",
                                   "cancel_decision_kit_change", "generate_scorecard")]
    pick = lambda stage: [t["name"] for t in _ai()._tools_for_stage(names, stage)]  # noqa: E731
    assert pick({}) == ["generate_scorecard"]
    assert pick({"kit": True}) == ["request_decision_kit_change", "generate_scorecard"]
    assert pick({"kit": True, "kit_change_pending": True}) == [t["name"] for t in names]
    assert pick(None) == [t["name"] for t in names]


def test_a_scoring_step_refused_for_credits_ends_the_turn_with_the_plain_answer(client, app, db, team, monkeypatch):
    from app.billing_runtime_ai import ModernOperationRefused

    rubric = {"criteria": [{"key": "value", "label": "Value", "weight": 1.0}], "source": "user",
              "approval_status": "approved", "presented_at": "2026-12-03T18:00:00Z",
              "approved_by_user_at": "2026-12-03T18:01:00Z"}
    thread_id = _seed(team, rubric=rubric)
    capture = _install(monkeypatch, rounds=[[("generate_scorecard", {
        "idea_description": "Bid on the regional contract", "user_request_quote": "score it"})]])

    def refused(*_a, **_k):
        raise ModernOperationRefused("credit_exhausted", required_credits=50_000, available_credits=20_000)

    monkeypatch.setattr(_ai(), "_execute_mutation_tool", refused)

    payload = _send(client, app, team, thread_id, message="Go ahead and score it")

    assert len(capture.requests) == 1  # no second AI round after the refusal
    [action] = payload["actions"]
    assert action["tool"] == "generate_scorecard" and action["result"]["ends_turn"] is True
    assert action["result"]["code"] in {"insufficient_credits", "thinking_power_exhausted"}
    _db.session.expire_all()
    history = UserSession.query.filter_by(session_id=thread_id).one().payload["chat_history"]
    statuses = [m["artifact"]["data"] for m in history if (m.get("artifact") or {}).get("type") == "status"]
    assert statuses and statuses[-1]["message"] == action["result"]["error"]


def test_data_instructions_follow_real_connector_data(monkeypatch):
    monkeypatch.setattr(_ai(), "_user_has_active_connector", lambda _uid: False)
    stage = lambda session: _ai()._decision_stage(session, user_id=1)["data"]  # noqa: E731
    assert stage({"connector_context_snapshot": {"total_connected": 0, "connectors": [], "alerts": []},
                  "data_context_connector_ids": []}) is False
    assert stage({"connector_context_snapshot": {"total_connected": 1}}) is True
    assert stage({"data_context_connector_ids": ["snowflake"]}) is True
    monkeypatch.setattr(_ai(), "_user_has_active_connector", lambda _uid: True)
    assert stage({}) is True


def test_a_scoring_step_refused_for_capacity_ends_the_turn_with_the_scoring_answer(client, app, db, team, monkeypatch):
    from app.billing_runtime_ai import ModernOperationRefused

    rubric = {"criteria": [{"key": "value", "label": "Value", "weight": 1.0}], "source": "user",
              "approval_status": "approved", "presented_at": "2026-12-03T18:00:00Z",
              "approved_by_user_at": "2026-12-03T18:01:00Z"}
    thread_id = _seed(team, rubric=rubric)
    capture = _install(monkeypatch, rounds=[[("generate_scorecard", {
        "idea_description": "Bid on the regional contract", "user_request_quote": "score it"})]])

    def refused(*_a, **_k):
        raise ModernOperationRefused("capacity_denied")

    monkeypatch.setattr(_ai(), "_execute_mutation_tool", refused)

    payload = _send(client, app, team, thread_id, message="Go ahead and score it")

    assert len(capture.requests) == 1  # no further AI round after the refusal
    [action] = payload["actions"]
    result = action["result"]
    assert result["ends_turn"] is True and result["code"] == "scoring_refused"
    assert result["credits_charged"] == 0 and result["error"]
    _db.session.expire_all()
    history = UserSession.query.filter_by(session_id=thread_id).one().payload["chat_history"]
    statuses = [m["artifact"]["data"] for m in history if (m.get("artifact") or {}).get("type") == "status"]
    assert statuses and statuses[-1]["message"] == result["error"]


APPROVED_RUBRIC = {"criteria": [{"key": "value", "label": "Value", "weight": 1.0}], "source": "user",
                   "approval_status": "approved", "presented_at": "2026-12-03T18:00:00Z",
                   "approved_by_user_at": "2026-12-03T18:01:00Z"}


def _scorecard():
    ref = {"id": "ev_1", "kind": "conversation", "excerpt": "margin is about 12%", "evidence_role": "support",
           "captured_at": "2026-12-04T00:00:00", "locator": {"message_index": 0, "start": 1, "end": 9}}
    return {
        "id": "sc-9", "name": "Bid", "jaspen_score": 58, "score_category": "Fair", "data_confidence": 50,
        "initial_jaspen_score": 58, "executive_summary": "Bid scores 58/100.",
        "scoring_weights": {"value": 1.0},
        "dimensions": {"value": {"label": "Value", "score": 58, "raw_score": 70, "confidence": "medium",
                                 "evidence_status": "evidence_backed", "rationale": "Stated margin.",
                                 "what_would_improve": "A cost breakdown.", "evidence_references": [ref]}},
        "evidence_profile": {"evidence_backed_pct": 100, "assumption_dependent_pct": 0,
                             "criteria": [{"key": "value", "capped": True, "cap": 58}], "claims": ["x" * 4000]},
        "top_risks": [{"risk": "Margin erosion", "probability": "Medium", "impact": None}],
        "neutral_criteria": [], "npv_irr_analysis": {"npv_3_year": None},
        "section_provenance": {"top_risks": "derived_from_conversation", "valuation": "missing"},
        "_evidence_corpus": "the whole conversation" * 200, "rubric": APPROVED_RUBRIC,
    }


def test_the_model_reads_a_scorecard_summary_while_the_member_keeps_the_full_scorecard(client, app, db, team,
                                                                                       monkeypatch):
    thread_id = _seed(team, rubric=APPROVED_RUBRIC)
    capture = _install(monkeypatch, rounds=[[("generate_scorecard", {
        "idea_description": "Bid on the regional contract", "user_request_quote": "score it"})]])
    full = _scorecard()

    def scored(*_a, **_k):
        return {"ok": True, "tool": "generate_scorecard", "confirmation": "Generated scorecard 'Bid' (58).",
                "scorecard": full, "neutral_criteria": [], "evaluation_id": "ev-1",
                "artifact": {"type": "scorecard", "data": full}}

    monkeypatch.setattr(_ai(), "_execute_mutation_tool", scored)

    payload = _send(client, app, team, thread_id, message="Go ahead and score it")

    [action] = payload["actions"]
    assert action["result"]["scorecard"] == full  # the member's action, card and history keep everything
    tool_result = capture.requests[1]["messages"][-1]["content"][0]
    model_view = json.loads(tool_result["content"])
    assert "scorecard" not in model_view and "artifact" not in model_view
    assert model_view["card_shown_to_member"] == "scorecard"
    summary = model_view["scorecard_summary"]
    assert (summary["name"], summary["jaspen_score"], summary["score_category"]) == ("Bid", 58, "Fair")
    [criterion] = summary["criteria"]
    assert criterion["weight"] == 1.0 and criterion["raw_score"] == 70 and criterion["evidence_cap"] == 58
    assert criterion["evidence"] == [{"id": "ev_1", "kind": "conversation", "excerpt": "margin is about 12%",
                                      "evidence_role": "support"}]
    assert summary["top_risks"] == [{"risk": "Margin erosion", "probability": "Medium"}]
    assert summary["missing_sections"] == ["valuation"] and "npv_irr_analysis" not in summary
    assert "_evidence_corpus" not in summary and "rubric" not in summary and "claims" not in json.dumps(summary)
    assert len(tool_result["content"]) < len(json.dumps(full)) / 4


def test_other_tool_results_reach_the_model_unchanged():
    result = {"ok": True, "tool": "set_scoring_rubric", "rubric": APPROVED_RUBRIC, "artifact": {"type": "rubric"}}
    assert _ai()._model_tool_result(result) is result


def test_an_approved_rubric_is_given_to_the_model_as_in_force(client, app, db, team, monkeypatch):
    capture = _install(monkeypatch)
    _send(client, app, team, _seed(team, rubric=APPROVED_RUBRIC))
    system = capture.requests[0]["system"]
    assert '"criteria":[{"label":"Value","weight":1.0}]' in system
    assert "This approved rubric is in force" in system


def test_a_proposed_rubric_is_not_described_as_in_force(client, app, db, team, monkeypatch):
    capture = _install(monkeypatch)
    proposed = {**APPROVED_RUBRIC, "approval_status": "proposed", "source": "jaspen_proposed"}
    proposed.pop("approved_by_user_at")
    _send(client, app, team, _seed(team, rubric=proposed))
    system = capture.requests[0]["system"]
    assert '"status":"proposed"' in system and "in force" not in system


def test_every_instruction_says_to_save_proposed_criteria_first():
    """The prompt and the tool description agree, so a proposal is saved before it is offered."""
    prompt = _ai()._system_prompt_prefix({})
    contract = prompt[prompt.index("FIRST-TURN DECISION CONTRACT"):prompt.index("PRESENT YOUR SHORTLIST")]
    delivery = prompt[prompt.index("RUBRIC DELIVERY"):prompt.index("CUSTOM SCORING RUBRIC")]
    closing = next(line for line in prompt.split("\n") if line.startswith("- Only call mutation tools"))
    tool = next(t for t in _ai()._anthropic_tool_definitions(enable_mutation_tools=True)
                if t["name"] == "set_scoring_rubric")

    assert "before you introduce it or write the choice block" in contract
    assert "a rubric you saved with set_scoring_rubric in this turn" in delivery
    assert "a rubric proposed in this reply" not in delivery
    assert "set_scoring_rubric is not limited by this rule" in closing
    assert "whenever you propose criteria yourself" in tool["description"]
