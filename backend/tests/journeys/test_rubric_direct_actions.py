"""Approving and showing a rubric without redundant AI calls (Dec 3 2026 staging investigation).

* Approve rubric is a direct, saved action on the exact version shown: no AI call, no credits.
* A turn that only shows the saved rubric ends with the card: one provider call, not two.
  The AI can still say it has more to do after the card (``continue_after``).
"""

import json
import uuid

import pytest

from app import db as _db
from app.models import AIOperation, UsageEvent, UserSession
from tests.journeys import test_turn_project_tools as tools
from tests.journeys.test_turn_project_tools import (  # noqa: F401  (fixtures)
    _disable_rate_limiting_for_this_file, _headers, _seed_project, outsider, team,
)

CONTINUE_URL = "/api/v1/ai-agent/conversation/continue"
RUBRIC = {
    "criteria": [
        {"key": "value", "label": "Value", "weight": 0.6},
        {"key": "risk", "label": "Risk", "weight": 0.4},
    ],
    "source": "jaspen_proposed",
    "approval_status": "proposed",
    "presented_at": "2026-12-03T18:00:00Z",
}


def _approve_url(thread_id):
    return f"/api/v1/ai-agent/threads/{thread_id}/rubric/approve"


def _stored(thread_id):
    _db.session.expire_all()
    return UserSession.query.filter_by(session_id=thread_id).one()


def _seed(team, *, rubric=RUBRIC, card=True):
    thread_id = f"t-rubric-{uuid.uuid4().hex[:8]}"
    _seed_project(team["owner"], team["org"], thread_id, rubric=rubric)
    if card:
        from app.routes import ai_agent
        from app.routes.sessions import save_user_sessions
        row = _stored(thread_id)
        payload = json.loads(json.dumps(row.payload))
        payload["chat_history"].append({"role": "assistant", "content": "",
                                        "artifact": ai_agent._rubric_card(payload["scoring_rubric"])})
        assert save_user_sessions(team["owner"].id, {thread_id: payload})
    return thread_id


def _version(thread_id):
    from app.routes import ai_agent
    return ai_agent.rubric_version(_stored(thread_id).payload["scoring_rubric"])


@pytest.fixture
def no_ai(monkeypatch):
    from app.routes import ai_agent

    def forbidden(*_a, **_k):
        raise AssertionError("approving a rubric never calls an AI provider")

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", forbidden)
    monkeypatch.setattr(ai_agent, "_generate_assistant_reply", forbidden)
    monkeypatch.setattr(ai_agent, "_stream_assistant_reply_events", forbidden)


@pytest.mark.parametrize("actor", ["owner", "editor"])
def test_approve_records_the_shown_version_without_an_ai_call(client, app, db, team, no_ai, actor):
    thread_id = _seed(team)
    version = _version(thread_id)
    operations, events = AIOperation.query.count(), UsageEvent.query.count()
    credits = team[actor].credits_remaining

    response = client.post(_approve_url(thread_id), headers=_headers(app, team[actor]), json={"version": version})

    body = response.get_json()
    assert response.status_code == 200, body
    assert (body["approved"], body["already_approved"]) == (True, False)
    assert body["artifact"]["data"]["status"] == "approved" and body["artifact"]["data"]["actions"] == []
    stored = _stored(thread_id).payload
    rubric = stored["scoring_rubric"]
    assert (rubric["approval_status"], rubric["source"]) == ("approved", "user")
    assert rubric["criteria"] == RUBRIC["criteria"]  # exactly the version shown
    # The card in the conversation now shows the approval; no message was added.
    assert stored["chat_history"][-1]["artifact"]["data"]["status"] == "approved"
    assert len(stored["chat_history"]) == 3
    assert (AIOperation.query.count(), UsageEvent.query.count()) == (operations, events)
    _db.session.expire_all()
    assert type(team[actor]).query.get(team[actor].id).credits_remaining == credits


def test_approving_again_is_idempotent_and_writes_nothing(client, app, db, team, no_ai):
    thread_id = _seed(team)
    version = _version(thread_id)
    headers = _headers(app, team["owner"])
    assert client.post(_approve_url(thread_id), headers=headers, json={"version": version}).status_code == 200
    revision = int(_stored(thread_id).revision or 1)

    again = client.post(_approve_url(thread_id), headers=headers, json={"version": version})

    assert again.status_code == 200
    assert (again.get_json()["approved"], again.get_json()["already_approved"]) == (True, True)
    assert int(_stored(thread_id).revision or 1) == revision


def test_a_changed_rubric_is_not_approved_and_the_current_one_comes_back(client, app, db, team, no_ai):
    thread_id = _seed(team)
    stale = _version(thread_id)
    from app.routes.sessions import save_user_sessions
    payload = json.loads(json.dumps(_stored(thread_id).payload))
    payload["scoring_rubric"]["criteria"][0]["weight"] = 0.7
    payload["scoring_rubric"]["criteria"][1]["weight"] = 0.3
    assert save_user_sessions(team["owner"].id, {thread_id: payload})

    response = client.post(_approve_url(thread_id), headers=_headers(app, team["owner"]), json={"version": stale})

    body = response.get_json()
    assert response.status_code == 409 and body["code"] == "rubric_changed"
    assert [row["weight_pct"] for row in body["artifact"]["data"]["criteria"]] == [70, 30]
    assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "proposed"


def test_an_unshown_or_missing_rubric_is_not_approved(client, app, db, team, no_ai):
    unshown = _seed(team, rubric={k: v for k, v in RUBRIC.items() if k != "presented_at"}, card=False)
    response = client.post(_approve_url(unshown), headers=_headers(app, team["owner"]),
                           json={"version": _version(unshown)})
    assert response.status_code == 409 and response.get_json()["code"] == "presented_rubric_required"

    missing = f"t-none-{uuid.uuid4().hex[:6]}"
    _seed_project(team["owner"], team["org"], missing)
    response = client.post(_approve_url(missing), headers=_headers(app, team["owner"]), json={"version": "x"})
    assert response.status_code == 404 and response.get_json()["code"] == "rubric_not_found"

    response = client.post(_approve_url(missing), headers=_headers(app, team["owner"]), json={})
    assert response.status_code == 400


def test_a_viewer_or_another_organization_cannot_approve(client, app, db, team, outsider, no_ai):
    thread_id = _seed(team)
    version = _version(thread_id)
    viewer = client.post(_approve_url(thread_id), headers=_headers(app, team["viewer"]), json={"version": version})
    assert viewer.status_code == 403
    stranger = client.post(_approve_url(thread_id), headers=_headers(app, outsider["user"]),
                           json={"version": version})
    assert stranger.status_code in {403, 404}
    assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "proposed"


def test_the_chat_tool_accepts_an_already_approved_rubric_without_saving_again(app, db, team):
    from app.routes import ai_agent
    thread_id = _seed(team)
    owner = team["owner"]
    first = ai_agent._execute_mutation_tool(
        "approve_presented_rubric", {"user_request_quote": "Approve", "version": _version(thread_id)}, user=owner, user_id=owner.id,
        thread_id=thread_id, user_message="Approve this rubric")
    assert first["ok"] is True
    revision = int(_stored(thread_id).revision or 1)
    again = ai_agent._execute_mutation_tool(
        "approve_presented_rubric", {"user_request_quote": "Approve", "version": _version(thread_id)}, user=owner, user_id=owner.id,
        thread_id=thread_id, user_message="Approve this rubric")
    assert again["ok"] is True and again["rubric"]["approval_status"] == "approved"
    assert int(_stored(thread_id).revision or 1) == revision


def test_repeating_button_approval_in_chat_keeps_one_approved_card(client, app, db, team, monkeypatch):
    thread_id = _seed(team)
    headers = _headers(app, team["owner"])
    version = _version(thread_id)
    assert client.post(_approve_url(thread_id), headers=headers, json={"version": version}).status_code == 200

    tools._install_scripted_model(monkeypatch, [
        ("approve_presented_rubric", {"user_request_quote": "yes, approved", "version": version}),
    ])
    response = client.post(CONTINUE_URL, headers=headers, json={
        "thread_id": thread_id,
        "message": "yes, approved",
    })
    assert response.status_code == 200, response.get_json()
    payload = response.get_json()
    assert payload["actions"][0]["result"]["already_approved"] is True
    assert not payload.get("artifact_messages")

    session = _stored(thread_id).payload
    rubric_cards = [message["artifact"]["data"] for message in session["chat_history"]
                    if (message.get("artifact") or {}).get("type") == "rubric"]
    assert [(card["version"], card["status"]) for card in rubric_cards] == [(version, "approved")]
    assert not session.get("scorecard_queue")


def _chat(client, headers, monkeypatch, thread_id, message, steps, *, stream=False, fail=False):
    """One chat turn whose model asks for ``steps`` (one tool per round), then answers or fails."""
    from app.routes import ai_agent
    from tests.journeys.test_free_session_blockers import _RubricStreamManager, _sse_events
    tools._install_scripted_model(monkeypatch, [])
    script = [tools._response([tools._tool_block(name, value, f"toolu_{index}")], "tool_use")
              for index, (name, value) in enumerate(steps)]

    def create(_client, *, model_name, stream=False, **kwargs):
        if "decision recorder" in str(kwargs.get("system") or ""):
            return tools._response([tools._text_block("")]), model_name
        if not script and fail:
            raise ai_agent.ConversationProviderUnavailable("all providers down")
        response = script.pop(0) if script else tools._response([tools._text_block("Noted.")])
        return (_RubricStreamManager(response) if stream else response), model_name

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
    response = client.post(f"{CONTINUE_URL}?stream=1" if stream else CONTINUE_URL, headers=headers,
                           json={"thread_id": thread_id, "message": message})
    return _sse_events(response)[-1] if stream else response.get_json()


def _cards(thread_id):
    history = _stored(thread_id).payload["chat_history"]
    return [(index, entry["artifact"]["data"]["version"], entry["artifact"]["data"]["status"])
            for index, entry in enumerate(history) if (entry.get("artifact") or {}).get("type") == "rubric"]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_chat_approval_updates_original_card_before_scoring(client, app, db, team, monkeypatch, stream):
    thread_id = _seed(team)
    version = _version(thread_id)
    headers = _headers(app, team["owner"])
    payload = _chat(client, headers, monkeypatch, thread_id, "Approved", [
        ("approve_presented_rubric", {"user_request_quote": "Approved", "version": version}),
    ], stream=stream)
    assert payload["actions"][0]["result"]["ok"] is True, payload
    assert _cards(thread_id) == [(2, version, "approved")]
    [update] = payload["artifact_messages"]
    assert update["replace_existing"] is True
    assert update["artifact"]["data"]["status"] == "approved"
    stored = _stored(thread_id).payload
    assert stored["scoring_rubric"]["approval_status"] == "approved"
    # The reply is the last message. Undo cannot revert an approval, so it is not offered.
    assert payload["assistant_message_index"] == len(stored["chat_history"]) - 1
    assert payload["undo_available"] is False

    # The next turn queues the scoring and does not bring the table back.
    scored = _chat(client, headers, monkeypatch, thread_id, "Score Alpha", [
        ("queue_scorecards", {"ideas": [{"name": "Alpha"}], "user_request_quote": "Score Alpha"}),
    ], stream=stream)
    assert scored["actions"][0]["result"]["ok"] is True, scored
    assert _cards(thread_id) == [(2, version, "approved")]


def test_chat_approval_card_survives_an_outage_after_the_approval(client, app, db, team, monkeypatch):
    thread_id = _seed(team)
    version = _version(thread_id)
    payload = _chat(client, _headers(app, team["owner"]), monkeypatch, thread_id, "Approved", [
        ("approve_presented_rubric", {"user_request_quote": "Approved", "version": version}),
    ], fail=True)
    assert payload["reply"] != "Noted." and payload["actions"][0]["result"]["ok"] is True, payload
    assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "approved"
    assert _cards(thread_id) == [(2, version, "approved")]


def test_an_approved_table_is_shown_again_only_when_asked_for(client, app, db, team, monkeypatch):
    thread_id = _seed(team)
    version = _version(thread_id)
    payload = _chat(client, _headers(app, team["owner"]), monkeypatch, thread_id, "Approved, show it again", [
        ("approve_presented_rubric", {"user_request_quote": "Approved", "version": version}),
        ("show_scoring_rubric", {}),
    ])
    [shown] = [entry for entry in payload["artifact_messages"] if entry["artifact"]["type"] == "rubric"]
    assert not shown.get("replace_existing")
    cards = _cards(thread_id)
    assert len(cards) == 2 and {card[1:] for card in cards} == {(version, "approved")}


def test_the_users_own_approved_criteria_are_not_repeated_when_scoring_starts(client, app, db, team, monkeypatch):
    thread_id = _seed(team)
    headers = _headers(app, team["owner"])
    # Changed criteria are a new version, so their table appears.
    changed = _chat(client, headers, monkeypatch, thread_id, "Use Cost 70 and Speed 30", [
        ("set_scoring_rubric", {"criteria": [{"label": "Cost", "weight": 70}, {"label": "Speed", "weight": 30}],
                                "criteria_source": "user", "user_request_quote": "Use Cost 70 and Speed 30"}),
    ])
    assert changed["actions"][0]["result"]["rubric"]["approval_status"] == "approved"
    before = _cards(thread_id)
    assert [card[2] for card in before] == ["proposed", "approved"] and before[0][1] != before[1][1]

    scored = _chat(client, headers, monkeypatch, thread_id, "Score Alpha", [
        ("queue_scorecards", {"ideas": [{"name": "Alpha"}], "user_request_quote": "Score Alpha"}),
    ])
    assert scored["actions"][0]["result"]["ok"] is True, scored
    assert _cards(thread_id) == before


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("tool", ["generate_scorecard", "queue_scorecards"])
def test_asking_to_score_the_shown_criteria_approves_their_table_in_place(
    client, app, db, team, monkeypatch, tool, stream,
):
    from app.routes import strategy
    monkeypatch.setattr(strategy, "get_llm_client", lambda: object())
    monkeypatch.setattr(strategy, "_generate_jaspen_scorecard", lambda *_a, **_k: (
        {"jaspen_score": 61, "dimensions": {}},
        {"provider": "test", "model": "claude-sonnet-5", "input_tokens": 1, "output_tokens": 1}))
    thread_id = _seed(team)
    version = _version(thread_id)
    quote = {"user_request_quote": "Score Alpha now"}
    value = ({"name": "Alpha", "idea_description": "Alpha", **quote} if tool == "generate_scorecard"
             else {"ideas": [{"name": "Alpha"}], **quote})
    payload = _chat(client, _headers(app, team["owner"]), monkeypatch, thread_id, "Score Alpha now", [(tool, value)],
                    stream=stream)
    assert payload["actions"][0]["result"]["ok"] is True, payload
    assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "approved"
    assert _cards(thread_id) == [(2, version, "approved")]
    [update] = [entry for entry in payload["artifact_messages"] if entry["artifact"]["type"] == "rubric"]
    assert update["replace_existing"] is True


# ── Approving by button while a chat turn is running ──

@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_a_button_approval_during_a_turn_loses_nothing(client, app, db, team, monkeypatch, stream):
    from app.routes import ai_agent
    thread_id = _seed(team)
    version = _version(thread_id)
    headers = _headers(app, team["owner"])
    before = [entry.get("content") for entry in _stored(thread_id).payload["chat_history"]]
    clicked = []

    real = ai_agent._completed_provider_round

    def approve_meanwhile(**kwargs):  # the reply is written; the turn has not saved yet
        if not clicked:
            clicked.append(None)
            _db.session.commit()  # SQLite locks the whole file; PostgreSQL would lock only the credit rows
            with app.app_context(), app.test_client() as other:  # another request: its own session
                clicked[0] = other.post(_approve_url(thread_id), headers=headers, json={"version": version})
        return real(**kwargs)

    monkeypatch.setattr(ai_agent, "_completed_provider_round", approve_meanwhile)
    payload = _chat(client, headers, monkeypatch, thread_id, "Tell me more", [], stream=stream)

    assert clicked[0].status_code == 200 and clicked[0].get_json()["approved"] is True
    assert payload["reply"] == "Noted."
    stored = _stored(thread_id).payload
    assert stored["scoring_rubric"]["approval_status"] == "approved"
    assert _cards(thread_id) == [(2, version, "approved")]
    assert [entry.get("content") for entry in stored["chat_history"]] == [*before, "Tell me more", "Noted."]


def test_a_turn_saved_during_a_button_approval_loses_nothing(client, app, db, team, monkeypatch):
    from app.routes import ai_agent
    thread_id = _seed(team)
    version = _version(thread_id)
    headers = _headers(app, team["owner"])
    before = [entry.get("content") for entry in _stored(thread_id).payload["chat_history"]]
    real, turns = ai_agent._approve_stored_rubric, []

    def turn_meanwhile(session, **kwargs):  # the approval has read the project; it has not saved yet
        result = real(session, **kwargs)
        if not turns:
            turns.append(None)
            with app.app_context(), app.test_client() as other:  # another request: its own session
                turns[0] = _chat(other, headers, monkeypatch, thread_id, "Tell me more", [])
        return result

    monkeypatch.setattr(ai_agent, "_approve_stored_rubric", turn_meanwhile)
    response = client.post(_approve_url(thread_id), headers=headers, json={"version": version})

    assert response.status_code == 200, response.get_json()
    assert turns[0]["reply"] == "Noted."
    stored = _stored(thread_id).payload
    assert stored["scoring_rubric"]["approval_status"] == "approved"
    assert _cards(thread_id) == [(2, version, "approved")]
    assert [entry.get("content") for entry in stored["chat_history"]] == [*before, "Tell me more", "Noted."]


def test_the_ai_sees_a_direct_approval_in_its_state(client, app, db, team, no_ai):
    from app.routes import ai_agent
    thread_id = _seed(team)
    owner = team["owner"]
    assert '"status":"proposed"' in ai_agent._decision_kit_prompt_suffix(owner.id, thread_id)
    client.post(_approve_url(thread_id), headers=_headers(app, owner), json={"version": _version(thread_id)})
    assert '"status":"approved"' in ai_agent._decision_kit_prompt_suffix(owner.id, thread_id)


# --------------------------------------------------------------------------
# Showing the saved rubric: one provider call
# --------------------------------------------------------------------------

class _RoundModel:
    """Each scripted round is a list of (tool, input) blocks after some text."""

    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.reply_calls = 0

    def create(self, client, *, model_name, stream=False, strict_model=False, **kwargs):
        assert not stream
        if "decision recorder" in str(kwargs.get("system") or ""):
            return tools._response([tools._text_block("")]), model_name
        self.reply_calls += 1
        if self.rounds:
            blocks = [tools._text_block("Here is the rubric we are using.")]
            blocks += [tools._tool_block(name, tool_input, f"toolu_{self.reply_calls}_{i}")
                       for i, (name, tool_input) in enumerate(self.rounds.pop(0))]
            return tools._response(blocks, "tool_use"), model_name
        return tools._response([tools._text_block("Done.")]), model_name


def _install(monkeypatch, rounds):
    model = _RoundModel(rounds)
    tools._install_scripted_model(monkeypatch, [])
    from app.routes import ai_agent
    monkeypatch.setattr(ai_agent, "_anthropic_message_create", model.create)
    return model


@pytest.mark.parametrize("already_presented", [False, True])
def test_showing_the_saved_rubric_is_one_provider_call(client, app, db, team, monkeypatch, already_presented):
    rubric = RUBRIC if already_presented else {k: v for k, v in RUBRIC.items() if k != "presented_at"}
    thread_id = _seed(team, rubric=rubric, card=already_presented)
    model = _install(monkeypatch, [[("show_scoring_rubric", {})]])

    response = client.post(CONTINUE_URL, headers=_headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "Show me the rubric again"})

    payload = response.get_json()
    assert response.status_code == 200, payload
    assert model.reply_calls == 1
    assert payload["reply"] == "Here is the rubric we are using."
    assert [item["tool"] for item in payload["actions"]] == ["show_scoring_rubric"]
    stored = _stored(thread_id).payload
    assert stored["scoring_rubric"]["presented_at"]
    card_index = payload["assistant_message_index"] + (1 if already_presented else -1)
    assert stored["chat_history"][card_index]["artifact"]["data"]["version"] == _version(thread_id)


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_reply_presents_a_saved_unshown_rubric_before_requesting_approval(client, app, db, team, monkeypatch, stream):
    from app.routes import ai_agent

    # Recreate the reported symptom without assuming why the original card was absent.
    thread_id = _seed(team, rubric={k: v for k, v in RUBRIC.items() if k != "presented_at"}, card=False)
    headers = _headers(app, team["owner"])
    version = _version(thread_id)
    model = tools._install_scripted_model(monkeypatch, [])
    approval_prompt = "Please approve the proposed rubric."

    def reply_without_card(client, *, model_name, **kwargs):
        if "decision recorder" in str(kwargs.get("system") or ""):
            return model.create(client, model_name=model_name, **kwargs)
        return tools._response([tools._text_block(approval_prompt)]), model_name

    def stream_without_card(*args, state, **kwargs):
        yield {"type": "delta", "text": approval_prompt}
        state["reply"] = approval_prompt

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", reply_without_card)
    monkeypatch.setattr(ai_agent, "_stream_assistant_reply_events", stream_without_card)
    first = client.post(f"{CONTINUE_URL}?stream=1" if stream else CONTINUE_URL, headers=headers, json={
        "thread_id": thread_id, "message": "Can we move ahead?",
    })
    assert first.status_code == 200, first.get_data(as_text=True)
    if stream:
        events = [json.loads(line[6:]) for line in first.get_data(as_text=True).splitlines()
                  if line.startswith("data: ")]
        assert [event["type"] for event in events] == ["done"]
        payload = events[0]
    else:
        payload = first.get_json()
    assert payload["reply"] == approval_prompt
    [entry] = payload["artifact_messages"]
    assert entry["before_reply"] is True
    assert entry["artifact"]["data"]["version"] == version
    assert entry["artifact"]["data"]["status"] == "proposed"
    history = _stored(thread_id).payload["chat_history"]
    reply_index = payload["assistant_message_index"]
    assert history[reply_index - 1]["artifact"] == entry["artifact"]
    assert history[reply_index]["content"] == approval_prompt

    approved = client.post(_approve_url(thread_id), headers=headers, json={"version": version})
    assert approved.status_code == 200, approved.get_json()
    session = _stored(thread_id).payload
    assert session["scoring_rubric"]["approval_status"] == "approved"
    assert not session.get("scorecard_queue")


@pytest.mark.parametrize("rounds", [
    [[("show_scoring_rubric", {"continue_after": True})]],
    [[("show_scoring_rubric", {}), ("set_scoring_rubric", {"criteria": tools.NEW_CRITERIA})]],
], ids=["ai-continues", "mixed-round"])
def test_a_display_with_more_to_do_keeps_the_turn_going(client, app, db, team, monkeypatch, rounds):
    thread_id = _seed(team)
    model = _install(monkeypatch, rounds)

    response = client.post(CONTINUE_URL, headers=_headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "Show the rubric, then change it"})

    assert response.status_code == 200, response.get_json()
    assert model.reply_calls == 2
    assert response.get_json()["reply"].endswith("Done.")


def test_the_display_only_rule_reads_the_round():
    from app.routes import ai_agent
    shown = {"tool": "show_scoring_rubric", "input": {}, "result": {"ok": True}}
    assert ai_agent._round_only_displays([shown], 1) is True
    assert ai_agent._round_only_displays([shown], 2) is False  # another tool in the round
    assert ai_agent._round_only_displays([{**shown, "result": {"ok": False}}], 1) is False
    assert ai_agent._round_only_displays([{**shown, "input": {"continue_after": True}}], 1) is False
    assert ai_agent._round_only_displays([], 0) is False


# --------------------------------------------------------------------------
# Scoring: never triggered by approval; proactive once approved; on request at any time
# --------------------------------------------------------------------------

def _guard(session, *, turn, quote=None, message="Here is more context."):
    from app.routes import ai_agent
    return ai_agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=turn, mutations_this_turn=0,
        user_message=message, user_request_quote=quote, session=session)


@pytest.mark.parametrize("turn", [1, 3])
def test_jaspen_may_score_proactively_once_the_rubric_is_approved(app, turn):
    approved = {**json.loads(json.dumps(RUBRIC)), "approval_status": "approved", "source": "user"}
    assert _guard({"scoring_rubric": approved}, turn=turn) is None


def test_a_proposed_rubric_waits_for_approval_unless_the_user_asks_to_score(app):
    proposed = {"scoring_rubric": json.loads(json.dumps(RUBRIC))}
    blocked = _guard(proposed, turn=3)
    assert blocked["code"] == "rubric_approval_required"
    asked = {"scoring_rubric": json.loads(json.dumps(RUBRIC))}
    assert _guard(asked, turn=1, quote="score it now", message="Just score it now.") is None


def test_approving_the_rubric_does_not_score(client, app, db, team, no_ai):
    thread_id = _seed(team)
    client.post(_approve_url(thread_id), headers=_headers(app, team["owner"]), json={"version": _version(thread_id)})
    stored = _stored(thread_id).payload
    assert not (stored.get("result") or {}).get("scorecard_snapshots")
    assert not stored.get("scoring_intent")


# ── Revising an approved rubric (Dec 5 2026 Free comparison: revisions were a dead end) ──

def _finish_turn(team, thread_id, result):
    """What the turn does with the tool's result: apply it to the session and show its card."""
    from app.routes import ai_agent
    from app.routes.sessions import save_user_sessions
    payload = json.loads(json.dumps(_stored(thread_id).payload))
    ai_agent._apply_rubric_action_to_session(payload, [{"tool": "set_scoring_rubric", "result": result}])
    payload["chat_history"].append({"role": "assistant", "content": "",
                                    "artifact": ai_agent._rubric_card(payload["scoring_rubric"])})
    assert save_user_sessions(team["owner"].id, {thread_id: payload})


def _revise(team, thread_id, *, quote=None, source="jaspen"):
    from app.routes import ai_agent
    return ai_agent._execute_mutation_tool(
        "set_scoring_rubric",
        {"criteria": [{"label": "Value", "weight": 50}, {"label": "Risk", "weight": 30},
                      {"label": "Staffing risk", "weight": 20, "is_risk": True}],
         "criteria_source": source, **({"user_request_quote": quote} if quote else {})},
        user=team["owner"], user_id=team["owner"].id, thread_id=thread_id,
        user_message="Add a criterion for staffing risk at about 20% of the weight.",
    )


@pytest.mark.parametrize("quote,source", [
    (None, "jaspen"),
    # The AI meant the user's instruction but abbreviated the quote: the revision still reaches the user.
    ("add a criterion for staffing risk ... 20%", "user"),
])
def test_a_revised_approved_rubric_is_shown_approved_and_scored(client, app, db, team, no_ai, quote, source):
    approved = {**json.loads(json.dumps(RUBRIC)), "approval_status": "approved", "source": "user"}
    thread_id = _seed(team, rubric=approved)
    approved_version = _version(thread_id)

    result = _revise(team, thread_id, quote=quote, source=source)

    assert result["ok"] and result["artifact"]["data"]["status"] != "approved"
    stored = _stored(thread_id).payload
    revision = stored["scoring_rubric"]
    assert revision["approval_status"] == "proposed"
    assert [c["label"] for c in revision["criteria"]] == ["Value", "Risk", "Staffing risk"]
    assert revision["revision_of"] == approved_version
    assert [r["approval_status"] for r in stored["rubric_history"]] == ["approved"]
    assert "rubric_proposal" not in stored
    # Not scored on the revision before the user approves it.
    assert _guard({"scoring_rubric": json.loads(json.dumps(revision))}, turn=3)["code"] == "rubric_approval_required"

    _finish_turn(team, thread_id, result)
    stored = _stored(thread_id).payload
    assert [r["approval_status"] for r in stored["rubric_history"]] == ["approved"]  # recorded once
    response = client.post(_approve_url(thread_id), headers=_headers(app, team["owner"]),
                           json={"version": _version(thread_id)})

    assert response.status_code == 200, response.get_json()
    now = _stored(thread_id).payload["scoring_rubric"]
    assert now["approval_status"] == "approved"
    assert [c["label"] for c in now["criteria"]] == ["Value", "Risk", "Staffing risk"]
    assert _guard({"scoring_rubric": now}, turn=3) is None  # proceeds to scoring


def test_going_back_to_the_approved_rubric_restores_its_approval(app, db, team):
    approved = {**json.loads(json.dumps(RUBRIC)), "approval_status": "approved", "source": "user"}
    thread_id = _seed(team, rubric=approved)
    from app.routes import ai_agent

    def set_rubric(message, **extra):
        return ai_agent._execute_mutation_tool(
            "set_scoring_rubric",
            {"criteria": [{"label": "Value", "weight": 60}, {"label": "Risk", "weight": 40}], **extra},
            user=team["owner"], user_id=team["owner"].id, thread_id=thread_id, user_message=message)

    # The user's own Value 60 / Risk 40, approved, then a revision, then back to their version.
    assert set_rubric("Use Value 60 and Risk 40.", criteria_source="user",
                      user_request_quote="Value 60 and Risk 40")["rubric"]["approval_status"] == "approved"
    _revise(team, thread_id)
    back = set_rubric("Actually, go back to what I had.", criteria_source="jaspen")
    assert back["ok"]
    assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "approved"


@pytest.mark.parametrize("existing", [False, True], ids=["fresh", "approved-generic"])
def test_contextual_rubric_is_persisted_approved_then_used_for_both_options(
    client, app, db, team, monkeypatch, existing,
):
    from app.routes import ai_agent, strategy

    owner = team["owner"]
    headers = _headers(app, owner)
    old_version = None
    if existing:
        generic = {
            "criteria": strategy.default_objective_rubric(),
            "source": "user",
            "approval_status": "approved",
            "presented_at": "2026-12-03T18:00:00Z",
        }
        thread_id = _seed(team, rubric=generic)
        old_version = _version(thread_id)
        url = CONTINUE_URL
    else:
        thread_id = f"t-contextual-{uuid.uuid4().hex[:8]}"
        url = tools.START_URL

    criteria = [
        {"label": "Annual cost", "weight": 60, "description": "Compare premiums and expected payments."},
        {"label": "Catastrophic exposure", "weight": 40, "description": "Compare potential financial loss."},
    ]
    steps = [("set_scoring_rubric", {"criteria_source": "jaspen", "criteria": criteria})]
    if not existing:
        steps.insert(0, ("show_scoring_rubric", {}))
    model = tools._install_scripted_model(monkeypatch, steps)
    response = client.post(url, headers=headers, json={
        "thread_id": thread_id,
        "message": "Propose criteria for choosing between employer health insurance and paying directly.",
    })
    assert response.status_code == 200, response.get_json()
    if not existing:
        assert response.get_json()["actions"][0]["result"]["code"] == "rubric_unavailable"
    card = next(item["artifact"]["data"] for item in response.get_json()["artifact_messages"]
                if item["artifact"]["type"] == "rubric")
    assert card["status"] == "proposed"
    assert [row["description"] for row in card["criteria"]] == [row["description"] for row in criteria]
    assert card["version"] == _version(thread_id)
    if existing:
        history = _stored(thread_id).payload["rubric_history"]
        assert [ai_agent.rubric_version(item) for item in history] == [old_version]
        assert history[0]["approval_status"] == "approved"
        model.steps = [("approve_presented_rubric", {"user_request_quote": "Looks good", "version": old_version})]
        stale = client.post(CONTINUE_URL, headers=headers, json={"thread_id": thread_id, "message": "Looks good."})
        assert stale.get_json()["actions"][0]["result"]["code"] == "rubric_changed"
        assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "proposed"

    options = [{"name": "Employer coverage"}, {"name": "Self pay"}]
    model.steps = [
        ("approve_presented_rubric", {"user_request_quote": "I approve this rubric", "version": card["version"]}),
        ("queue_scorecards", {"ideas": options}),
    ]
    approved = client.post(CONTINUE_URL, headers=headers, json={
        "thread_id": thread_id, "message": "I approve this rubric.",
    })
    assert approved.status_code == 200, approved.get_json()
    assert approved.get_json()["actions"][1]["result"]["code"] == "rubric_approval_only"
    session = _stored(thread_id).payload
    assert session["scoring_rubric"]["approval_status"] == "approved"
    assert not session.get("scorecard_queue")

    model.steps = [("queue_scorecards", {"ideas": options, "user_request_quote": "Score both options"})]
    queued = client.post(CONTINUE_URL, headers=headers, json={
        "thread_id": thread_id, "message": "Score both options.",
    })
    assert queued.status_code == 200, queued.get_json()
    queue = _stored(thread_id).payload["scorecard_queue"]
    assert {item["rubric_version"] for item in queue} == {card["version"]}

    def score_response(_messages, **_kwargs):
        return json.dumps({"dimensions": {
            "annual_cost": {"score": 60, "confidence": "low", "rationale": "Costs vary."},
            "catastrophic_exposure": {"score": 70, "confidence": "low", "rationale": "Exposure varies."},
        }}), {"provider": "scripted", "input_tokens": 20, "output_tokens": 10, "total_tokens": 30}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", score_response)
    scored = []
    for option in options:
        result = client.post(f"/api/v1/strategy/threads/{thread_id}/score-next", headers=headers, json=option)
        assert result.status_code == 200 and result.get_json().get("scorecard"), result.get_json()
        scorecard = result.get_json()["scorecard"]
        assert set(scorecard["dimensions"]) == {"annual_cost", "catastrophic_exposure"}
        scored.append(scorecard["id"])

    bundle = client.get(f"/api/v1/strategy/threads/{thread_id}/bundle", headers=headers)
    assert bundle.status_code == 200
    durable = _stored(thread_id).payload
    assert not durable["scorecard_queue"]
    assert len(set(scored)) == 2 and all(card_id in json.dumps(bundle.get_json()) for card_id in scored)
    assert durable["scoring_rubric"]["approval_status"] == "approved"


def test_failed_rubric_save_does_not_report_a_proposal(app, db, team, monkeypatch):
    from app.routes import ai_agent

    thread_id = _seed(team)
    owner = team["owner"]
    original = _version(thread_id)
    monkeypatch.setattr(ai_agent, "save_one_project", lambda *_args, **_kwargs: False)

    result = ai_agent._execute_mutation_tool(
        "set_scoring_rubric", {"criteria_source": "jaspen", "criteria": tools.NEW_CRITERIA},
        user=owner, user_id=owner.id, thread_id=thread_id,
    )
    assert result["code"] == "rubric_save_failed"
    assert "artifact" not in result
    assert _version(thread_id) == original


def test_queued_option_does_not_score_after_approved_rubric_changes(client, app, db, team, no_ai):
    from app.routes import ai_agent
    from app.routes.sessions import save_project_session

    approved = {**RUBRIC, "approval_status": "approved"}
    thread_id = _seed(team, rubric=approved)
    owner = team["owner"]
    old_version = _version(thread_id)
    session = _stored(thread_id).payload
    assert save_project_session(owner.id, thread_id, {
        **session,
        "scorecard_queue": [{"name": "Option A", "rubric_version": old_version}],
        "scoring_rubric": {**approved, "criteria": [{**approved["criteria"][0], "weight": 1.0}]},
    })
    assert ai_agent.rubric_version(_stored(thread_id).payload["scoring_rubric"]) != old_version

    response = client.post(f"/api/v1/strategy/threads/{thread_id}/score-next",
                           headers=_headers(app, owner), json={"name": "Option A"})
    assert response.status_code == 409
    assert response.get_json()["code"] == "rubric_changed"


@pytest.mark.parametrize("explicit", [False, True])
def test_free_decision_scores_from_conversational_evidence_after_approval(
    client, app, db, team, monkeypatch, explicit,
):
    from app.routes import ai_agent, strategy

    headers = _headers(app, team["owner"])
    thread_id = f"t-free-health-{uuid.uuid4().hex[:8]}"
    criteria = [
        {"label": "Annual cost", "weight": 55, "description": "Compare premiums and payments."},
        {"label": "Access to care", "weight": 45, "description": "Compare access and continuity."},
    ]
    model = tools._install_scripted_model(monkeypatch, [
        ("set_scoring_rubric", {"criteria_source": "jaspen", "criteria": criteria}),
    ])
    start = client.post(tools.START_URL, headers=headers, json={
        "thread_id": thread_id, "message": "Should I take employer insurance or pay directly from savings?",
    })
    assert start.status_code == 200, start.get_json()
    version = _version(thread_id)
    assert _stored(thread_id).payload["scoring_rubric"]["approval_status"] == "proposed"

    dependent_history = "My dependent has no ongoing prescriptions and only has routine preventive care."
    evidence_calls = []

    def extract(*_args, **kwargs):
        prompt = kwargs["messages"][0]["content"]
        evidence_calls.append(prompt)
        signals = [
            {"id": "options", "label": "Decision alternatives", "captured": True,
             "value_summary": "Employer coverage or direct pay", "evidence_quote": "employer insurance or pay directly"},
            {"id": "care", "label": "Dependent care history", "captured": False},
            {"id": "claims", "label": "Historical claims", "captured": False},
            {"id": "prices", "label": "Direct-pay rates", "captured": False},
        ]
        if dependent_history in prompt:
            signals = [{
                "id": "care", "label": "Dependent care history", "captured": True, "scope": "decision",
                "value_summary": "Routine preventive care only", "evidence_quote": dependent_history,
            }]
        return json.dumps({"signals": signals, "title": "Health coverage choice"}), {}, None

    monkeypatch.setattr(ai_agent, "execute_customer_text_operation", extract)
    refresh_url = f"/api/v1/ai-agent/threads/{thread_id}/knowledge/refresh"
    assert client.post(refresh_url, headers=headers).get_json()["confidence"] == 25
    for fact in ("The employer plan costs $140 per month.", dependent_history):
        reply = client.post(CONTINUE_URL, headers=headers, json={"thread_id": thread_id, "message": fact})
        assert reply.status_code == 200, reply.get_json()
        insights = client.post(refresh_url, headers=headers).get_json()
    assert insights["confidence"] == 50
    assert next(signal for signal in insights["signals"] if signal["id"] == "care")["value_summary"] == "Routine preventive care only"

    approve = client.post(_approve_url(thread_id), headers=headers, json={"version": version})
    assert approve.status_code == 200 and approve.get_json()["approved"]
    assert not _stored(thread_id).payload.get("scorecard_queue")

    # Even if the model chooses an option write before reading the decision
    # evidence, the conversational request supplies no option-specific fact.
    model.steps = [
        ("set_option_attributes", {"option": "Direct pay", "fields": [{
            "key": "monthly_cost", "value": 140, "source": "user",
            "evidence": "The employer plan costs $140 per month.",
        }]}),
        ("get_readiness_snapshot", {}),
    ]
    reconcile = client.post(CONTINUE_URL, headers=headers, json={
        "thread_id": thread_id, "message": "Why is my shared evidence missing from Insights?",
    })
    assert reconcile.status_code == 200, reconcile.get_json()
    action_results = tools._tool_results_by_name(reconcile.get_json())
    assert not action_results["set_option_attributes"]["ok"]
    assert action_results["get_readiness_snapshot"] == {key: insights[key] for key in ("signals", "confidence")}
    assert not _stored(thread_id).payload.get("option_attributes_by_key")

    options = [{"name": "Employer insurance"}, {"name": "Direct pay"}]
    latest = "Score both with the available evidence." if explicit else "The decision horizon is the next enrollment year."
    tool_input = {"ideas": options}
    if explicit:
        tool_input["user_request_quote"] = latest
    model.steps = [("queue_scorecards", tool_input)]
    queued = client.post(CONTINUE_URL, headers=headers, json={"thread_id": thread_id, "message": latest})
    assert queued.status_code == 200, queued.get_json()
    assert any(row["tool"] == "queue_scorecards" and row["success"] for row in queued.get_json()["mutations"])
    assert {item["rubric_version"] for item in _stored(thread_id).payload["scorecard_queue"]} == {version}

    judge_prompts = []

    def judge(messages, **_kwargs):
        prompt = json.dumps(messages)
        judge_prompts.append(prompt)
        assert dependent_history in prompt
        access_score = 65 if "Option: Employer insurance" in prompt else 52
        return json.dumps({"dimensions": {
            "annual_cost": {"score": 45, "confidence": "assumed", "source": "assumed",
                            "rationale": "Actual spending will vary.", "what_would_improve": "Actual costs."},
            "access_to_care": {"score": access_score, "confidence": "medium", "source": "conversation",
                               "rationale": "Routine visits are expected.", "evidence": [dependent_history]},
        }}), {"provider": "scripted", "input_tokens": 20, "output_tokens": 10, "total_tokens": 30}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", judge)
    for option in options:
        response = client.post(f"/api/v1/strategy/threads/{thread_id}/score-next", headers=headers, json=option)
        assert response.status_code == 200, response.get_json()
        card = response.get_json()["scorecard"]
        assert card["dimensions"]["annual_cost"]["confidence"] == "assumed"
        assert ai_agent.rubric_version(card["scoring_rubric"]) == version

    assert len(judge_prompts) == 2
    bundle = client.get(f"/api/v1/strategy/threads/{thread_id}/bundle", headers=headers).get_json()
    assert len(bundle["scorecard_snapshots"]) == 2
    assert bundle["scorecard_queue"] == []
    assert len({card["jaspen_score"] for card in bundle["scorecard_snapshots"]}) == 2

    model.steps = [("generate_tradeoff_comparison", {})]
    compared = client.post(CONTINUE_URL, headers=headers, json={
        "thread_id": thread_id, "message": "Show me the trade-offs between the two scorecards.",
    })
    assert compared.status_code == 200, compared.get_json()
    tradeoff = next(entry["artifact"]["data"] for entry in compared.get_json()["artifact_messages"]
                    if entry["artifact"]["type"] == "tradeoff")
    assert [card["project_name"] for card in tradeoff["snapshots"]] == [option["name"] for option in options]
    assert _stored(thread_id).payload["knowledge_signals"]["confidence"] == 50
    refreshed = client.post(refresh_url, headers=headers).get_json()
    assert refreshed["confidence"] == 50
    calls_after_refresh = len(evidence_calls)
    assert client.post(refresh_url, headers=headers).get_json() == refreshed
    assert len(evidence_calls) == calls_after_refresh
