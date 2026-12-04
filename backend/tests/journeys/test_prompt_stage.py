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
