"""The three blockers that stopped a Free decision session (Dec 5 2026 staging comparison).

1. Rubric revisions after approval: covered in ``test_rubric_direct_actions.py`` (revise → approve → score).
2. A tool request cut off at the output limit is never run, in all four tool loops; the model gets one
   call with room for a complete request, then may only answer in words. The cut-off call is recorded as
   failed, so the existing settlement leaves it Jaspen-absorbed (the next call opens a new attempt).
3. Request limits follow the billed organization's plan, and Free's limits fit a full decision session.
"""

import copy
import json
import types
import uuid

import pytest

from app.ai_providers import anthropic as anthropic_provider
from app.ai_providers import gemini as gemini_provider
from app.ai_providers import observer
from app.models import UserSession
from tests.ai_reply_patterns import UNSAVED_RUBRIC_REPLY
from tests.journeys.test_conversation_turn_lifecycle import _sse_events
from tests.journeys import test_turn_project_tools as tools
from tests.journeys.test_turn_project_tools import (  # noqa: F401  (fixtures)
    _disable_rate_limiting_for_this_file, _headers, _seed_project, team,
)

CONTINUE_URL = "/api/v1/ai-agent/conversation/continue"
PARTIAL = {"option": "Bid on the contract"}  # what a cut-off request carried in the staging run
NO_CRITERIA = '\n[[choice]]\n{"options":[],"rubric_requirement":"none","needs_criteria":false}\n[[/choice]]'
COMPLETE = {"option": "Bid on the contract",
            "fields": [{"key": "staff_needed", "value": 2, "source": "user", "evidence": "two technicians"}]}


# ── Anthropic: scripted responses with a stop reason ─────────────────────────

class _CutOffModel:
    """Each step is ``(stop_reason, tool_input or None)``; afterwards the model answers in words."""

    def __init__(self, steps):
        self.steps, self.calls = list(steps), []

    def create(self, client, *, model_name, stream=False, strict_model=False, **kwargs):
        assert not stream
        if "decision recorder" in str(kwargs.get("system") or ""):
            return tools._response([tools._text_block("")]), model_name
        self.calls.append(kwargs)
        if self.steps:
            stop, tool_input = self.steps.pop(0)
            blocks = [tools._text_block("Saving those facts.")]
            if tool_input is not None:
                blocks.append(tools._tool_block("set_option_attributes", tool_input, f"toolu_{len(self.calls)}"))
            return tools._response(blocks, stop), model_name
        return tools._response([tools._text_block("Done.")]), model_name


def _results(call):
    return [item for message in call["messages"] if isinstance(message.get("content"), list)
            for item in message["content"] if isinstance(item, dict) and item.get("type") == "tool_result"]


@pytest.fixture
def ran(monkeypatch):
    from app.routes import ai_agent
    calls = []
    real = ai_agent._execute_local_tool

    def spy(tool_name, tool_input, **kwargs):
        calls.append((tool_name, tool_input))
        return real(tool_name, tool_input, **kwargs)

    monkeypatch.setattr(ai_agent, "_execute_local_tool", spy)
    return calls


def _turn(client, app, team, monkeypatch, steps):
    thread_id = "t-cutoff-" + json.dumps(len(steps))
    _seed_project(team["owner"], team["org"], thread_id)
    tools._install_scripted_model(monkeypatch, [])
    model = _CutOffModel(steps)
    from app.routes import ai_agent
    monkeypatch.setattr(ai_agent, "_anthropic_message_create", model.create)
    response = client.post(CONTINUE_URL, headers=_headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": "We need two certified technicians."})
    assert response.status_code == 200, response.get_json()
    return model, response.get_json()


def test_a_cut_off_tool_request_is_not_run_and_is_retried_with_room(client, app, db, team, monkeypatch, ran):
    model, payload = _turn(client, app, team, monkeypatch, [("max_tokens", PARTIAL), ("tool_use", COMPLETE)])

    assert ran == [("set_option_attributes", COMPLETE)]  # the partial input never reached the tool
    assert [c["max_tokens"] for c in model.calls] == [1500, 4096, 4096]
    cut_off = json.loads(_results(model.calls[1])[0]["content"])  # the first tool result of the turn
    assert cut_off["code"] == "tool_input_cut_off" and cut_off["ok"] is False
    assert payload["reply"].endswith("Done.")


def test_a_second_cut_off_leaves_only_a_reply_in_words(client, app, db, team, monkeypatch, ran):
    model, payload = _turn(client, app, team, monkeypatch, [("max_tokens", PARTIAL), ("max_tokens", PARTIAL)])

    assert ran == []
    assert len(model.calls) == 3
    assert [tool["name"] for tool in model.calls[2]["tools"]] == ["finish_reply"]
    assert "tool_choice" not in model.calls[1]
    assert payload["reply"].endswith("Done.")


def test_a_complete_tool_request_runs_as_before(client, app, db, team, monkeypatch, ran):
    model, _payload = _turn(client, app, team, monkeypatch, [("tool_use", COMPLETE)])
    assert ran == [("set_option_attributes", COMPLETE)]
    assert [c["max_tokens"] for c in model.calls] == [1500, 1500]


# ── The streaming Anthropic loop and both Gemini loops share the same rule ──

def _loop_kwargs(team, thread_id):
    return dict(session={"session_id": thread_id, "chat_history": []}, user=team["owner"],
                user_id=team["owner"].id, thread_id=thread_id)


class _FakeStream:
    def __init__(self, message):
        self.message = message

    def __iter__(self):
        return iter([])

    def get_final_message(self):
        return self.message


class _FakeManager:
    def __init__(self, message):
        self.stream = _FakeStream(message)

    def __enter__(self):
        return self.stream

    def __exit__(self, *_exc):
        return False


def test_the_streaming_loop_never_runs_a_cut_off_request(app, db, team, monkeypatch, ran):
    thread_id = "t-cutoff-stream"
    _seed_project(team["owner"], team["org"], thread_id)
    tools._install_scripted_model(monkeypatch, [])
    from app.routes import ai_agent
    sent = []
    script = [tools._response([tools._tool_block("set_option_attributes", PARTIAL, "toolu_1")], "max_tokens"),
              tools._response([tools._tool_block("set_option_attributes", PARTIAL, "toolu_2")], "max_tokens"),
              tools._response([tools._text_block("Nothing was saved yet." + NO_CRITERIA)])]

    def create(client, *, model_name, stream=False, **kwargs):
        sent.append(kwargs)
        return _FakeManager(script.pop(0)), model_name

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
    state = {}
    with app.test_request_context():
        list(ai_agent._stream_assistant_reply_events_anthropic(
            "We need two technicians.", [], {}, {"model_type": "pluto"}, state=state,
            **_loop_kwargs(team, thread_id)))

    assert ran == []
    assert [k["max_tokens"] for k in sent] == [1500, 4096, 1500]
    assert [tool["name"] for tool in sent[2]["tools"]] == ["finish_reply"]
    assert state["reply"] == "Nothing was saved yet." + NO_CRITERIA


class _GeminiResponse:
    def __init__(self, payload):
        self.payload, self.status_code = payload, 200

    def json(self):
        return self.payload

    def iter_lines(self, decode_unicode=True):
        message = self.payload["choices"][0]["message"]
        delta = {"content": message.get("content")}
        if message.get("tool_calls"):
            delta["tool_calls"] = [{**call, "index": i} for i, call in enumerate(message["tool_calls"])]
        chunk = {"choices": [{"delta": delta, "finish_reason": self.payload["choices"][0]["finish_reason"]}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        return iter([f"data: {json.dumps(chunk)}", "data: [DONE]"])


def _gemini(finish, arguments=None, text=None):
    message = {"role": "assistant", "content": text}
    if arguments is not None:
        message["tool_calls"] = [{"id": "call_1", "type": "function",
                                  "function": {"name": "set_option_attributes", "arguments": arguments}}]
    return {"choices": [{"finish_reason": finish, "message": message}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


@pytest.mark.parametrize("stream", [False, True], ids=["sync", "stream"])
def test_both_gemini_loops_never_run_a_cut_off_request(app, db, team, monkeypatch, ran, stream):
    thread_id = f"t-cutoff-gemini-{stream}"
    _seed_project(team["owner"], team["org"], thread_id)
    tools._install_scripted_model(monkeypatch, [])
    from app.routes import ai_agent
    monkeypatch.setattr(ai_agent, "_gemini_api_key", lambda: "test-key-not-real")
    sent = []
    script = [_gemini("length", '{"option": "Bid on the con'), _gemini("length", '{"option": "Bid'),
              _gemini("stop", text="Nothing was saved yet." + NO_CRITERIA)]

    def request(**kwargs):
        sent.append(kwargs)
        return _GeminiResponse(script.pop(0))

    monkeypatch.setattr(ai_agent, "_gemini_openai_request", request)
    selection = {"model_type": "pluto", "llm_model": "gemini-test"}
    with app.test_request_context():
        if stream:
            state = {}
            list(ai_agent._stream_assistant_reply_events_gemini(
                "We need two technicians.", [], {}, selection, state=state, **_loop_kwargs(team, thread_id)))
            reply = state["reply"]
        else:
            reply = ai_agent._generate_assistant_reply_gemini(
                "We need two technicians.", [], {}, selection, **_loop_kwargs(team, thread_id))[0]

    assert ran == []
    assert [k["max_tokens"] for k in sent] == [1500, 4096, 1500]
    assert [tool["function"]["name"] for tool in sent[2]["tools"]] == ["finish_reply"]
    assert reply == "Nothing was saved yet." + NO_CRITERIA


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_three_tool_rounds_have_one_words_only_closing_reply(app, db, team, monkeypatch, ran, provider, stream):
    thread_id = f"t-exhaustion-{provider}-{stream}"
    _seed_project(team["owner"], team["org"], thread_id)
    tools._install_scripted_model(monkeypatch, [])
    from app.routes import ai_agent
    sent = []
    closing_text = "The three requests are complete." + NO_CRITERIA
    if provider == "anthropic":
        script = [
            tools._response([tools._tool_block("set_option_attributes", COMPLETE, f"toolu_{i}")], "tool_use")
            for i in range(3)
        ] + [tools._response([tools._text_block(closing_text)])]

        def create(client, *, model_name, stream=False, **kwargs):
            sent.append(kwargs)
            response = script.pop(0)
            return (_FakeManager(response) if stream else response), model_name

        monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
        closing_tools = lambda call: [tool["name"] for tool in call["tools"]]
    else:
        monkeypatch.setattr(ai_agent, "_gemini_api_key", lambda: "test-key-not-real")
        script = [_gemini("tool_calls", json.dumps(COMPLETE)) for _ in range(3)]
        script.append(_gemini("stop", text=closing_text))

        def request(**kwargs):
            sent.append(kwargs)
            return _GeminiResponse(script.pop(0))

        monkeypatch.setattr(ai_agent, "_gemini_openai_request", request)
        closing_tools = lambda call: [tool["function"]["name"] for tool in call["tools"]]

    selection = {"model_type": "pluto", "llm_model": f"{provider}-test"}
    args = ("We need two technicians.", [], {}, selection)
    kwargs = _loop_kwargs(team, thread_id)
    with app.test_request_context():
        if stream:
            state = {}
            generate = getattr(ai_agent, f"_stream_assistant_reply_events_{provider}")
            list(generate(*args, state=state, **kwargs))
            reply = state["reply"]
        else:
            generate = getattr(ai_agent, f"_generate_assistant_reply_{provider}")
            reply = generate(*args, **kwargs)[0]

    assert ran == [("set_option_attributes", COMPLETE)] * 3
    assert len(sent) == 4
    assert all("tool_choice" not in call for call in sent[:3])
    assert closing_tools(sent[3]) == ["finish_reply"]
    assert all(call["max_tokens"] == 1500 for call in sent)
    assert reply == closing_text


# ── Rubric delivery: the model must ground rubric actions in a real card ──

class _RubricStream(_FakeStream):
    def __iter__(self):
        return iter([
            types.SimpleNamespace(type="content_block_delta",
                                  delta=types.SimpleNamespace(type="text_delta", text=block.text))
            for block in self.message.content if block.type == "text"
        ])


class _RubricStreamManager(_FakeManager):
    def __init__(self, message):
        self.stream = _RubricStream(message)


RUBRIC_OPENING = (
    "Choose between outsourcing distribution at a 10% margin, opening a depot at a 15% margin, "
    "or keeping our current partner at an 8% margin. Reliability and cash flow matter."
)
RUBRIC_CRITERIA = {
    "criteria_source": "jaspen",
    "criteria": [
        {"label": "Margin", "weight": 40},
        {"label": "Reliability", "weight": 35},
        {"label": "Cash flow", "weight": 25},
    ],
}
SAFE_ALTERNATIVE = (
    "We can compare the options at the information we have.\n"
    '[[choice]]\n{"question":"What should we do next?","options":[{"label":"Compare the options"}],'
    '"rubric_requirement":"none","needs_criteria":false}\n[[/choice]]'
)
GROUNDED_REPLY = UNSAVED_RUBRIC_REPLY.replace('"allow_multi":false', '"allow_multi":false,"rubric_requirement":"new"')
UNRELATED_CHOICE = SAFE_ALTERNATIVE.replace(',"rubric_requirement":"none","needs_criteria":false', '')
SAFE_PROSE = "Cash flow and reliability are the main trade-offs. We can compare the options."


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("scenario", [
    "omitted", "normal", "invalid", "cutoff", "alternative", "failed_recovery", "unverified_recovery",
    "unrelated_choice", "failed_prose", "recovered_prose", "rubric_unavailable",
])
def test_first_turn_rubric_delivery(client, app, db, team, monkeypatch, stream, scenario):
    from app.routes import ai_agent
    tools._install_scripted_model(monkeypatch, [])
    calls = []
    local_calls = []

    def text(value):
        return tools._response([tools._text_block(value)])

    def rubric(value, stop="tool_use"):
        return tools._response([tools._tool_block("set_scoring_rubric", value, f"rubric-{uuid.uuid4().hex[:8]}")], stop)

    scripts = {
        "omitted": [text(UNSAVED_RUBRIC_REPLY), rubric(RUBRIC_CRITERIA), text(GROUNDED_REPLY)],
        "normal": [rubric(RUBRIC_CRITERIA), text(GROUNDED_REPLY)],
        "invalid": [rubric({"criteria": []}), rubric(RUBRIC_CRITERIA), text(GROUNDED_REPLY)],
        "cutoff": [rubric({"criteria": []}, "max_tokens"), rubric(RUBRIC_CRITERIA), text(GROUNDED_REPLY)],
        "alternative": [text(UNSAVED_RUBRIC_REPLY), text(SAFE_ALTERNATIVE)],
        "failed_recovery": [text(UNSAVED_RUBRIC_REPLY), rubric({"criteria": []}), text(SAFE_ALTERNATIVE)],
        "unverified_recovery": [text(UNSAVED_RUBRIC_REPLY), text(UNSAVED_RUBRIC_REPLY)],
        "unrelated_choice": [text(UNRELATED_CHOICE), text(UNRELATED_CHOICE)],
        "failed_prose": [rubric({"criteria": []}), text(SAFE_PROSE), text(SAFE_PROSE)],
        "recovered_prose": [text(UNSAVED_RUBRIC_REPLY), text(SAFE_PROSE)],
        "rubric_unavailable": [tools._response([
            tools._tool_block("show_scoring_rubric", {}, "missing-rubric"),
        ], "tool_use"), text(SAFE_PROSE), text(SAFE_PROSE)],
    }
    script = scripts[scenario]
    expected = len(script)

    def create(_client, *, model_name, stream=False, **kwargs):
        if "decision recorder" in str(kwargs.get("system") or ""):
            return tools._response([tools._text_block("")]), model_name
        calls.append(copy.deepcopy(kwargs))
        response = script.pop(0)
        return (_RubricStreamManager(response) if stream else response), model_name

    real = ai_agent._execute_local_tool

    def spy(tool_name, tool_input, **kwargs):
        local_calls.append(tool_name)
        return real(tool_name, tool_input, **kwargs)

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
    monkeypatch.setattr(ai_agent, "_execute_local_tool", spy)
    thread_id = "thread_" + uuid.uuid4().hex[:16]
    response = client.post(
        tools.START_URL + ("?stream=1" if stream else ""),
        headers=tools._headers(app, team["owner"]),
        json={"thread_id": thread_id, "message": RUBRIC_OPENING},
    )
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert response.status_code == 200, payload
    assert len(calls) == expected
    row = UserSession.query.filter_by(session_id=thread_id).one()
    session = row.payload
    cards = [m["artifact"] for m in session["chat_history"] if m.get("artifact", {}).get("type") == "rubric"]
    text_messages = [m["content"] for m in session["chat_history"] if m["role"] == "assistant" and not m.get("artifact")]
    reply = "\n".join(text_messages)
    if scenario in {"omitted", "normal", "invalid", "cutoff"}:
        assert len(cards) == 1
        assert cards[0] == ai_agent._rubric_card(session["scoring_rubric"])
        assert session["scoring_rubric"]["presented_at"]
        assert "Use this rubric" in reply
    elif scenario not in {"alternative", "failed_recovery"}:
        # Only an explicit "not needed" goes without criteria: Jaspen proposes its starter criteria.
        assert [card["data"]["status"] for card in cards] == ["proposed"]
        # A button that uses "this rubric" stays because the table it acts on is now saved and shown.
        assert reply.strip() and ("Use this rubric" in reply) == (scenario == "unverified_recovery")
        if "prose" in scenario or scenario == "rubric_unavailable":
            assert reply == SAFE_PROSE
    else:
        assert cards == []
        assert not session.get("scoring_rubric")
        assert "Use this rubric" not in reply
        assert "Adjust the rubric" not in reply
        assert reply.strip()
        assert "Compare the options" in reply
        assert not any(
            "This reply didn't finish" in str(m.get("artifact") or "")
            for m in session["chat_history"]
        )
    if stream:
        streamed = "".join(str(event.get("text") or "") for event in events if event.get("type") == "delta")
        # Only the verified final answer, never the discarded proposal, reaches the stream.
        assert streamed.count("Use this rubric") <= (1 if cards else 0)
        assert streamed.strip() == reply.strip()
    if scenario in {"invalid", "cutoff"}:
        results = [item for msg in calls[1]["messages"] for item in
                   (msg["content"] if isinstance(msg.get("content"), list) else [])
                   if isinstance(item, dict) and item.get("type") == "tool_result"]
        assert any(json.loads(result["content"]).get("code") == (
            "invalid_rubric" if scenario == "invalid" else "tool_input_cut_off"
        ) for result in results)
    if scenario == "cutoff":
        assert local_calls.count("set_scoring_rubric") == 1
        trace = [mutation for message in session["chat_history"] for mutation in message.get("mutations", [])]
        assert {"tool": "set_scoring_rubric", "success": False, "code": "tool_input_cut_off"} in trace
    if scenario == "normal":
        assert local_calls.count("set_scoring_rubric") == 1
    if scenario == "omitted":
        assert [tool["name"] for tool in calls[2]["tools"]] == ["finish_reply"]


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
def test_gemini_repairs_an_unbacked_rubric_choice(app, db, team, monkeypatch, ran, stream):
    thread_id = f"t-rubric-gemini-{stream}"
    _seed_project(team["owner"], team["org"], thread_id)
    tools._install_scripted_model(monkeypatch, [])
    from app.routes import ai_agent
    monkeypatch.setattr(ai_agent, "_gemini_api_key", lambda: "test-key-not-real")
    tool = _gemini("tool_calls", json.dumps(RUBRIC_CRITERIA))
    tool["choices"][0]["message"]["tool_calls"][0]["function"]["name"] = "set_scoring_rubric"
    script = [_gemini("stop", text=UNSAVED_RUBRIC_REPLY), tool, _gemini("stop", text=GROUNDED_REPLY)]
    sent = []

    def request(**kwargs):
        sent.append(copy.deepcopy(kwargs))
        return _GeminiResponse(script.pop(0))

    monkeypatch.setattr(ai_agent, "_gemini_openai_request", request)
    args = (RUBRIC_OPENING, [], {}, {"model_type": "pluto", "llm_model": "gemini-test"})
    kwargs = _loop_kwargs(team, thread_id)
    with app.test_request_context():
        if stream:
            state = {}
            list(ai_agent._stream_assistant_reply_events_gemini(*args, state=state, **kwargs))
            reply, actions = state["reply"], state["actions"]
        else:
            reply, _usage, actions, _mutations, _undo = ai_agent._generate_assistant_reply_gemini(*args, **kwargs)
    assert not script
    assert [tool["function"]["name"] for tool in sent[-1]["tools"]] == ["finish_reply"]
    assert ran == [("set_scoring_rubric", RUBRIC_CRITERIA)]
    assert reply == GROUNDED_REPLY
    assert actions[0]["result"]["artifact"]["type"] == "rubric"


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("scenario", ["existing", "new", "undeclared", "duplicate", "revision", "missing-existing"])
def test_same_turn_rubric_availability_and_cards(client, app, db, team, monkeypatch, stream, scenario):
    from app.routes import ai_agent

    tools._install_scripted_model(monkeypatch, [])
    calls = []

    def text(value):
        return tools._response([tools._text_block(value)])

    def rubric(value):
        return tools._response([
            tools._tool_block("set_scoring_rubric", value, f"rubric-{uuid.uuid4().hex[:8]}"),
        ], "tool_use")

    existing_reply = GROUNDED_REPLY.replace('"rubric_requirement":"new"', '"rubric_requirement":"existing"')
    revised = copy.deepcopy(RUBRIC_CRITERIA)
    revised["criteria"][0]["weight"] = 45
    revised["criteria"][1]["weight"] = 30
    scripts = {
        "existing": [rubric(RUBRIC_CRITERIA), text(existing_reply)],
        "new": [rubric(RUBRIC_CRITERIA), text(GROUNDED_REPLY)],
        "undeclared": [rubric(RUBRIC_CRITERIA), text(UNSAVED_RUBRIC_REPLY)],
        "duplicate": [rubric(RUBRIC_CRITERIA), rubric(RUBRIC_CRITERIA), text(GROUNDED_REPLY)],
        "revision": [rubric(RUBRIC_CRITERIA), rubric(revised), text(GROUNDED_REPLY)],
        "missing-existing": [text(existing_reply), text(SAFE_PROSE)],
    }
    script = scripts[scenario]
    expected_calls = len(script)
    expected_reply = script[-1].content[0].text

    def create(_client, *, model_name, stream=False, **kwargs):
        if "decision recorder" in str(kwargs.get("system") or ""):
            return text(""), model_name
        calls.append(copy.deepcopy(kwargs))
        # If an unnecessary correction occurs on the old path, record that call
        # and let the turn finish instead of failing on an exhausted mock script.
        response = script.pop(0) if script else text(SAFE_PROSE)
        return (_RubricStreamManager(response) if stream else response), model_name

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
    thread_id = "thread_" + uuid.uuid4().hex[:16]
    response = client.post(
        tools.START_URL + ("?stream=1" if stream else ""),
        headers=tools._headers(app, team["owner"]),
        json={"thread_id": thread_id, "message": RUBRIC_OPENING},
    )
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert response.status_code == 200, payload
    assert len(calls) == expected_calls, "Unexpected corrective call after a rubric was saved"
    assert payload["reply"] == expected_reply
    assert payload["reply"].strip()
    if stream:
        streamed = "".join(event.get("text") or "" for event in events if event.get("type") == "delta")
        assert streamed.strip() == expected_reply

    session = UserSession.query.filter_by(session_id=thread_id).one().payload
    response_cards = [m["artifact"] for m in payload["artifact_messages"] if m.get("artifact", {}).get("type") == "rubric"]
    stored_cards = [m["artifact"] for m in session["chat_history"] if m.get("artifact", {}).get("type") == "rubric"]
    action_cards = [a["result"]["artifact"] for a in payload["actions"]
                    if a.get("result", {}).get("artifact", {}).get("type") == "rubric"]
    # Pending presentation can place a card before the reply in chat history.
    # The exact artifact versions and their counts must still match the response.
    assert len(response_cards) == len(stored_cards)
    assert {c["data"]["version"]: c for c in response_cards} == {c["data"]["version"]: c for c in stored_cards}
    if scenario == "missing-existing":
        # The AI referred to criteria nobody saved, twice: the starter criteria are proposed.
        assert [card["data"]["status"] for card in response_cards] == ["proposed"]
        assert session["scoring_rubric"]["source"] == "jaspen_proposed"
        assert "Delivery check:" in str(calls[1]["messages"])
    else:
        assert session["scoring_rubric"]["presented_at"]
        assert "Use this rubric" in payload["reply"]
        expected_count = 2 if scenario == "revision" else 1
        assert len(response_cards) == expected_count
        assert len({card["data"]["version"] for card in response_cards}) == expected_count
        assert response_cards[-1] == ai_agent._rubric_card(session["scoring_rubric"])
        if scenario in {"duplicate", "revision"}:
            assert len(action_cards) == 2
            assert len({card["data"]["version"] for card in action_cards}) == expected_count


def test_pending_and_presented_rubrics_use_existing_delivery_state():
    from app.routes import ai_agent
    rubric = {"approval_status": "proposed", "criteria": [{"label": "Cash flow", "weight": 1}]}
    session = {"scoring_rubric": rubric}
    assert not ai_agent._rubric_reply_needs_recovery(GROUNDED_REPLY, session, [])
    existing = GROUNDED_REPLY.replace('"rubric_requirement":"new"', '"rubric_requirement":"existing"')
    assert not ai_agent._rubric_reply_needs_recovery(existing, session, [])
    rubric["presented_at"] = "2026-12-01T00:00:00Z"
    assert not ai_agent._rubric_reply_needs_recovery(existing, session, [])
    assert not ai_agent._rubric_reply_needs_recovery(GROUNDED_REPLY, session, [])
    card = {"tool": "set_scoring_rubric", "result": {"ok": True, "artifact": ai_agent._rubric_card(rubric)}}
    assert not ai_agent._rubric_reply_needs_recovery(GROUNDED_REPLY, {}, [card])
    assert not ai_agent._rubric_reply_needs_recovery(SAFE_ALTERNATIVE, {}, [])
    failed = {"tool": "set_scoring_rubric", "result": {"ok": False, "code": "invalid_rubric"}}
    assert not ai_agent._rubric_reply_needs_recovery(existing, session, [failed])
    assert not ai_agent._rubric_reply_needs_recovery(SAFE_PROSE, {}, [failed])


def test_stream_replaces_only_text_and_preserves_tool_events():
    from app.routes import ai_agent
    tool_use = {"type": "tool_use", "tool": "set_scoring_rubric"}
    tool_result = {"type": "tool_result", "tool": "set_scoring_rubric", "ok": False}
    draft = [{"type": "delta", "text": UNSAVED_RUBRIC_REPLY}, tool_use, tool_result,
             {"type": "delta", "text": SAFE_PROSE}]
    assert list(ai_agent._stream_delivered_reply(draft, SAFE_PROSE)) == [
        tool_use, tool_result, {"type": "delta", "text": SAFE_PROSE},
    ]
    answer = [tool_use, tool_result, {"type": "delta", "text": SAFE_PROSE}]
    assert list(ai_agent._stream_delivered_reply(answer, SAFE_PROSE)) == answer
    assert list(ai_agent._stream_delivered_reply(draft, "")) == [tool_use, tool_result]


# ── Billing: a cut-off call is recorded as failed, so it is not part of the charged attempt ──

class _Recorder:
    def __init__(self):
        self.calls = []

    def before_call(self, provider, model, request):
        self.calls.append({"model": model})
        return len(self.calls) - 1

    def after_call(self, handle, outcome, *, input_tokens, output_tokens, error=None, **_kwargs):
        self.calls[handle].update(outcome=outcome, output_tokens=output_tokens,
                                  error=type(error).__name__ if error else None)


def _message(stop, tool=True):
    content = [types.SimpleNamespace(type="tool_use", id="t", name="x", input={})] if tool else []
    return types.SimpleNamespace(id="msg", content=content, stop_reason=stop,
                                 usage=types.SimpleNamespace(input_tokens=10, output_tokens=1500))


class _Client:
    def __init__(self, message):
        self.message, self.messages = message, self

    def create(self, *, model, **_kwargs):
        return self.message

    def stream(self, *, model, **_kwargs):
        return _FakeManager(self.message)


@pytest.mark.parametrize("stream", [False, True], ids=["sync", "stream"])
@pytest.mark.parametrize("stop,tool,outcome", [
    ("max_tokens", True, "failed"), ("tool_use", True, "succeeded"), ("max_tokens", False, "succeeded"),
], ids=["cut-off-tool-request", "complete-tool-request", "cut-off-prose"])
def test_the_adapter_records_a_cut_off_tool_request_as_failed(stream, stop, tool, outcome):
    recorder = _Recorder()
    kwargs = dict(max_tokens=1500, system="s", messages=[{"role": "user", "content": "hi"}])
    with observer.observing(recorder):
        result, _model = anthropic_provider.message_create(_Client(_message(stop, tool)), candidates=["m"],
                                                          stream=stream, **kwargs)
        if stream:
            with result:
                pass
    assert recorder.calls[0]["outcome"] == outcome
    assert recorder.calls[0]["output_tokens"] == 1500  # usage is still recorded
    assert (recorder.calls[0]["error"] == "TruncatedToolCall") is (outcome == "failed")


def test_gemini_cut_off_tool_requests_are_recorded_as_failed(monkeypatch):
    recorder = _Recorder()
    responses = [_GeminiResponse(_gemini("length", '{"opt')), _GeminiResponse(_gemini("stop", text="ok"))]
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: responses.pop(0))
    for response in responses:
        response.raise_for_status = lambda: None
    with observer.observing(recorder):
        for _ in range(2):
            gemini_provider.chat_completion(model_name="g", system_prompt="s", messages=[], tools=[],
                                            max_tokens=10, temperature=0, api_key="k")
    assert [c["outcome"] for c in recorder.calls] == ["failed", "succeeded"]


@pytest.mark.parametrize("delivery", ["cutoff", "rubric-repair", "failed-rubric-save"])
def test_delivery_attempts_for_rubric_and_cutoff_recovery(delivery):
    """A tool failure within a delivered turn differs from discarding a provider draft."""
    from app.billing_runtime_ai import Phase12CallRecorder
    from app.routes import ai_agent

    class Ctx:
        def __init__(self):
            self.attempts, self.recorded = 0, []

        def begin_attempt(self):
            self.attempts += 1
            return self.attempts

        def check_call(self, **_kwargs):
            return {}

        def record_call(self, **kwargs):
            self.recorded.append(kwargs)

        def now(self):
            return None

    ctx = Ctx()
    recorder = Phase12CallRecorder(ctx)
    failed = ("failed", anthropic_provider.TruncatedToolCall("cut off")) if delivery == "cutoff" else ("succeeded", None)
    for index, (outcome, error) in enumerate((("succeeded", None), failed, ("succeeded", None))):
        if delivery == "rubric-repair" and index == 2:
            with observer.observing(recorder):
                observer.retry_unusable_attempt()
        elif delivery == "failed-rubric-save" and index == 2:
            recovery = ai_agent._ToolRoundRecovery(1500)
            with observer.observing(recorder):
                recovery.track_rubric_result("set_scoring_rubric", {"ok": False, "code": "invalid_rubric"})
            assert recovery.failed_rubric_requests == 1
        handle = recorder.before_call("anthropic", "m", {"max_output_tokens": 1500, "input_characters": 10})
        recorder.after_call(handle, outcome, input_tokens=10, output_tokens=1500, error=error)

    delivering_attempt = 1 if delivery == "failed-rubric-save" else 2
    assert [(c["attempt_number"], c["outcome"], c["error_category"]) for c in ctx.recorded] == [
        (1, "succeeded", None),
        (1, "failed", "TruncatedToolCall") if delivery == "cutoff" else (1, "succeeded", None),
        (delivering_attempt, "succeeded", None),
    ]
    assert recorder.delivered_attempt == delivering_attempt


# ── Request limits ──

def test_free_request_limits_fit_a_full_decision_session(app):
    from app.routes import ai_agent
    # ~7 chat turns, a rubric revision, one score request per option and follow-ups, with retries.
    assert ai_agent._limit_count(ai_agent._PLAN_HOURLY_LIMITS["free"]) >= 20
    assert ai_agent._limit_count(ai_agent._PLAN_DAILY_LIMITS["free"]) >= 40


def test_request_limits_follow_the_billed_organizations_plan(app, db, team, monkeypatch):
    from app.routes import ai_agent
    member = team["owner"]
    monkeypatch.setattr("app.billing_runtime_readers.billed_plan_key", lambda user, **_k: "team")
    with app.test_request_context():
        monkeypatch.setattr(ai_agent, "get_jwt_identity", lambda: member.id)
        assert ai_agent._request_limit_plan(member) == "team"
        assert ai_agent._plan_hourly_limit() == ai_agent._PLAN_HOURLY_LIMITS["team"]
        assert ai_agent._plan_daily_limit() == ai_agent._PLAN_DAILY_LIMITS["team"]
    monkeypatch.setattr("app.billing_runtime_readers.billed_plan_key", lambda user, **_k: "free")
    with app.test_request_context():
        assert ai_agent._plan_hourly_limit() == "20 per hour"


SAVED_WORDS = "Reliability is the main uncertainty."
MORE_WORDS = "Cash flow also matters."
CHOICE_ONLY = SAFE_ALTERNATIVE[SAFE_ALTERNATIVE.index("[[choice]]"):]
OLD_CHOICE = CHOICE_ONLY.replace("Compare the options", "Wait")
INTRO_LINE = "Here is what I would settle first:"
OPTION_A = "**Option A**\n\n**Strengths**\n\n- Fast to start\n\n**Risks**\n\n- Hiring\n\n---"
OPTION_B = "**Option B**\n\n**Strengths**\n\n- Lower cost\n\n**Risks**\n\n- Hiring\n\n---"


def _install_reply_rounds(monkeypatch, rounds):
    from app.routes import ai_agent

    tools._install_scripted_model(monkeypatch, [])
    monkeypatch.setattr(ai_agent, "_gemini_api_key", lambda: "test-key-not-real")
    calls = []

    def next_round(kwargs):
        calls.append(kwargs)
        step = rounds.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def create(_client, *, model_name, stream=False, **kwargs):
        if "decision recorder" in str(kwargs.get("system") or ""):
            return tools._response([tools._text_block("")]), model_name
        text, requests = next_round(kwargs)
        blocks = [tools._text_block(text)] if text else []
        blocks.extend(tools._tool_block(name, args, f"tool-{i}") for i, (name, args) in enumerate(requests))
        response = tools._response(blocks, "tool_use" if requests else "end_turn")
        return (_RubricStreamManager(response) if stream else response), model_name

    def request(**kwargs):
        text, requests = next_round(kwargs)
        payload = _gemini("tool_calls" if requests else "stop", text=text)
        if requests:
            payload["choices"][0]["message"]["tool_calls"] = [
                {"id": f"tool-{i}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                for i, (name, args) in enumerate(requests)
            ]
        return _GeminiResponse(payload)

    monkeypatch.setattr(ai_agent, "_anthropic_message_create", create)
    monkeypatch.setattr(ai_agent, "_gemini_openai_request", request)
    return calls


@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("scenario", ["rubric", "second_save", "lookup", "mixed_lookup", "failed_rubric", "mixed_failure", "background_note",
                                      "ends_turn", "corrective", "two_choices", "duplicate", "repeat_saved",
                                      "failure_one", "failure_two", "overflow", "credit_stop", "failed_scoring"])
def test_words_with_saved_work(app, db, team, monkeypatch, provider, stream, scenario):
    from app.routes import ai_agent
    from tests.test_credit_stop_confirmation import SCORED, CONFIRMATION, _credit_stop

    thread_id = "thread_" + uuid.uuid4().hex[:16]
    _seed_project(team["owner"], team["org"], thread_id)
    rubric = ("set_scoring_rubric", RUBRIC_CRITERIA)
    facts = ("set_option_attributes", COMPLETE)
    first = (SAVED_WORDS, [rubric])
    closing = (CHOICE_ONLY, [])
    scripts = {
        "rubric": [first, closing],
        "second_save": [first, (MORE_WORDS, [facts]), closing],
        "lookup": [(SAVED_WORDS, [("get_readiness_snapshot", {})]), closing],
        "mixed_lookup": [(SAVED_WORDS, [rubric, ("get_readiness_snapshot", {})]), closing],
        "mixed_failure": [(SAVED_WORDS, [rubric, ("query_connector_data", {})]), closing],
        "failed_rubric": [(SAVED_WORDS, [("set_scoring_rubric", {"criteria": []})]), closing],
        "background_note": [(SAVED_WORDS, [rubric, ("record_decision_context", {})]), closing],
        "ends_turn": [first, (MORE_WORDS, [("generate_execution_plan", {})])],
        "corrective": [(SAVED_WORDS, [facts]), (GROUNDED_REPLY, []), (MORE_WORDS, [rubric]), closing],
        "two_choices": [(SAVED_WORDS + "\n" + OLD_CHOICE + "\n" + MORE_WORDS, [rubric]), closing],
        "duplicate": [(SAVED_WORDS + "\n\n" + MORE_WORDS, [rubric]), (SAVED_WORDS + "\n\n" + CHOICE_ONLY, [])],
        "repeat_saved": [first, (SAVED_WORDS + "\n\n" + MORE_WORDS, [facts]), closing],
        "failure_one": [first, RuntimeError("provider down")],
        "failure_two": [first, ("", [facts]), RuntimeError("provider down")],
        "overflow": [first, ("", [facts]), ai_agent.ContextBudgetOverflow("context full")],
        "credit_stop": [first, ("", [("generate_scorecard", {})]), _credit_stop()],
        "failed_scoring": [first, (MORE_WORDS, [("generate_scorecard", {})]), closing],
    }
    rounds = scripts[scenario]
    expected_calls = len(rounds)
    calls = _install_reply_rounds(monkeypatch, rounds)
    retries = []
    retry = observer.retry_unusable_attempt

    def record_retry():
        retries.append(True)
        return retry()

    monkeypatch.setattr(observer, "retry_unusable_attempt", record_retry)
    real = ai_agent._execute_local_tool

    def execute(name, args, **kwargs):
        if name == "query_connector_data":
            return {"ok": False, "code": "not_connected"}, kwargs["mutations_this_turn"]
        if name == "record_decision_context":
            return {"ok": False, "code": "missing_quote"}, kwargs["mutations_this_turn"]
        if name == "generate_execution_plan":
            return {"ok": False, "ends_turn": True, "code": "credit_exhausted"}, kwargs["mutations_this_turn"]
        if name == "generate_scorecard":
            result = {"ok": False, "failure_state": True} if scenario == "failed_scoring" else SCORED
            return result, kwargs["mutations_this_turn"]
        return real(name, args, **kwargs)

    monkeypatch.setattr(ai_agent, "_execute_local_tool", execute)
    args = (RUBRIC_OPENING + " We need two technicians.", [], {}, {"model_type": "pluto", "llm_model": f"{provider}-test"})
    with app.test_request_context():
        if stream:
            state = {}
            events = list(getattr(ai_agent, f"_stream_assistant_reply_events_{provider}")(
                *args, state=state, **_loop_kwargs(team, thread_id)))
            reply, actions = state["reply"], state["actions"]
            assert "".join(event.get("text", "") for event in events if event["type"] == "delta") == reply
        else:
            reply, _, actions, _, _ = getattr(ai_agent, f"_generate_assistant_reply_{provider}")(
                *args, **_loop_kwargs(team, thread_id))
    assert len(calls) == expected_calls and not rounds
    assert len(retries) == (1 if scenario == "corrective" else 0)
    if scenario in {"lookup", "mixed_failure", "failed_rubric", "corrective", "failed_scoring"}:
        assert SAVED_WORDS not in reply
    else:
        assert reply.count(SAVED_WORDS) == 1
    if scenario in {"second_save", "ends_turn", "corrective", "two_choices", "duplicate", "repeat_saved"}:
        assert MORE_WORDS in reply
    if scenario in {"rubric", "second_save", "background_note", "two_choices", "duplicate", "repeat_saved", "corrective"}:
        assert reply.count("[[choice]]") == 1 and CHOICE_ONLY in reply
        assert OLD_CHOICE not in reply
    if scenario == "rubric":
        assert sum(a["result"].get("artifact", {}).get("type") == "rubric" for a in actions) == 1
    if scenario in {"second_save", "repeat_saved", "failure_two", "overflow", "corrective"}:
        assert any(a["tool"] == "set_option_attributes" and a["result"]["ok"] for a in actions)
    if scenario == "repeat_saved":
        assert reply == "\n\n".join([SAVED_WORDS, MORE_WORDS, CHOICE_ONLY])
    if scenario == "credit_stop":
        assert CONFIRMATION in reply
    if scenario == "failed_scoring":
        assert reply == ""
    if scenario == "corrective":
        assert GROUNDED_REPLY not in reply
        note = str(calls[2]["messages"])
        assert "Delivery check:" in note
        assert "not from the user" in note and "cannot see this note or your previous draft" in note


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
@pytest.mark.parametrize("first_words,second_words", [
    (SAVED_WORDS, None), (SAVED_WORDS, MORE_WORDS), (INTRO_LINE, None), (OPTION_A, OPTION_B),
], ids=["rubric", "second_save", "intro", "same_subheadings"])
def test_saved_rubric_words_reach_payload_and_history(
    client, app, db, team, monkeypatch, provider, stream, first_words, second_words,
):
    from app.routes import ai_agent

    rounds = [(first_words, [("set_scoring_rubric", RUBRIC_CRITERIA)])]
    if second_words:
        rounds.append((second_words, [("set_option_attributes", COMPLETE)]))
    rounds.append((CHOICE_ONLY, []))
    expected_calls = len(rounds)
    calls = _install_reply_rounds(monkeypatch, rounds)
    real_plan = ai_agent._conversation_route_plan

    def plan(*args, **kwargs):
        result = real_plan(*args, **kwargs)
        result["routes"] = [{**result["routes"][0], "provider": provider}]
        return result

    monkeypatch.setattr(ai_agent, "_conversation_route_plan", plan)
    thread_id = "thread_" + uuid.uuid4().hex[:16]
    response = client.post(tools.START_URL + ("?stream=1" if stream else ""),
                           headers=tools._headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": RUBRIC_OPENING + " We need two technicians."})
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert response.status_code == 200, payload
    assert len(calls) == expected_calls
    expected = [first_words, second_words, CHOICE_ONLY] if second_words else [first_words, CHOICE_ONLY]
    assert payload["reply"] == "\n\n".join(expected)
    if stream:
        assert "".join(event.get("text", "") for event in events if event["type"] == "delta") == payload["reply"]
    history = UserSession.query.filter_by(session_id=thread_id).one().payload["chat_history"]
    assert [m["content"] for m in history if m["role"] == "assistant" and not m.get("artifact")] == [payload["reply"]]
    assert sum(m.get("artifact", {}).get("type") == "rubric" for m in history) == 1
    assert sum(m.get("artifact", {}).get("type") == "rubric" for m in payload["artifact_messages"]) == 1


@pytest.mark.parametrize("stream", [False, True], ids=["json", "stream"])
@pytest.mark.parametrize("provider", ["anthropic", "gemini"])
def test_ordinary_reply_keeps_repeated_headings(client, app, db, team, monkeypatch, provider, stream):
    from app.routes import ai_agent

    comparison = "\n\n".join([OPTION_A, OPTION_B, CHOICE_ONLY])
    _install_reply_rounds(monkeypatch, [(comparison, [])])
    real_plan = ai_agent._conversation_route_plan

    def plan(*args, **kwargs):
        result = real_plan(*args, **kwargs)
        result["routes"] = [{**result["routes"][0], "provider": provider}]
        return result

    monkeypatch.setattr(ai_agent, "_conversation_route_plan", plan)
    thread_id = "thread_" + uuid.uuid4().hex[:16]
    response = client.post(tools.START_URL + ("?stream=1" if stream else ""),
                           headers=tools._headers(app, team["owner"]),
                           json={"thread_id": thread_id, "message": RUBRIC_OPENING})
    events = _sse_events(response) if stream else []
    payload = events[-1] if stream else response.get_json()
    assert payload["reply"] == comparison
    if stream:
        assert "".join(event.get("text", "") for event in events if event["type"] == "delta") == comparison
    history = UserSession.query.filter_by(session_id=thread_id).one().payload["chat_history"]
    assert [m["content"] for m in history if m["role"] == "assistant" and not m.get("artifact")] == [comparison]


@pytest.mark.parametrize("kept,closing,expected", [
    ([OPTION_A], OPTION_A + "\n\n" + CHOICE_ONLY, OPTION_A + "\n\n" + CHOICE_ONLY),
    ([OPTION_A + "\n\n" + CHOICE_ONLY], OPTION_A + "\n\n" + OPTION_B, OPTION_A + "\n\n" + CHOICE_ONLY + "\n\n" + OPTION_B),
    ([SAVED_WORDS, SAVED_WORDS + "\n\n" + MORE_WORDS], MORE_WORDS + "\n" + CHOICE_ONLY,
     "\n\n".join([SAVED_WORDS, MORE_WORDS, CHOICE_ONLY])),
    ([], SAVED_WORDS + "\n\n" + SAVED_WORDS, SAVED_WORDS + "\n\n" + SAVED_WORDS),
], ids=["restated", "restated_then_more", "partly_new_round", "one_message"])
def test_only_a_whole_repeated_message_is_removed(kept, closing, expected):
    from app.routes.ai_agent import _ToolRoundRecovery

    recovery = _ToolRoundRecovery(1000)
    recovery.kept_words = kept
    assert recovery.delivered_words(closing) == expected


def test_numeric_guard_preserves_choice_json(app, db, team):
    from app.routes import ai_agent
    from app.decision_capture import choice_block_payload

    choice = {"question": "Takes 5 minutes. What next?", "options": [
        {"label": "3 years", "description": "Takes 5 minutes. We can compare.", "exclusive": True},
        {"label": "Use margin", "description": "Uses your 12% margin"},
    ], "rubric_requirement": "none", "allow_multi": False, "allow_text": True}
    raw = "[[choice]]\n" + json.dumps(choice) + "\n[[/choice]]"
    with app.test_request_context():
        def clean(text):
            return ai_agent._sanitize_assistant_numeric_claims(
                text, user_message="Bid at a 12% margin?", session={}, user_id=team["owner"].id, thread_id="none")

        reply = clean("Hiring matters. Takes 5 minutes.\n" + raw)
        expected = copy.deepcopy(choice)
        expected["question"] = "What next?"
        expected["options"][0].pop("description")
        assert choice_block_payload(reply) == expected
        assert reply.startswith("Hiring matters.")
        assert "5 minutes" not in reply
        valid = "[[choice]]\n" + json.dumps(expected, indent=2) + "\n[[/choice]]"
        assert clean(valid) == valid



def test_gate_guard_preserves_choice_json(app, db, team):
    from app.routes import ai_agent
    from app.decision_capture import choice_block_payload

    choice = {"question": "The margin gate passed. What next?", "options": [
        {"label": "Gate passed", "description": "The margin gate passed."},
        {"label": "Wait", "description": "Review the evidence."},
    ], "allow_text": True, "rubric_requirement": "none"}
    raw = "[[choice]]\n" + json.dumps(choice) + "\n[[/choice]]"
    with app.test_request_context():
        reply = ai_agent._sanitize_gate_narration(raw, session={}, user_id=team["owner"].id, thread_id="none")
    choice["question"] = "What next?"
    choice["options"][0].pop("description")
    assert choice_block_payload(reply) == choice



@pytest.mark.parametrize("case", ["intro_colon", "md_heading", "question_colon", "desc_colon"])
def test_choice_introductions_and_fields_preserved(app, db, team, case):
    from app.routes import ai_agent

    choice = {"question": "What next?", "options": [
        {"label": "Yes", "description": "Go on"}, {"label": "No"},
    ], "allow_text": True, "rubric_requirement": "none"}
    prose = "Reliability matters."
    if case == "intro_colon":
        prose += "\n\n" + INTRO_LINE
    elif case == "md_heading":
        prose += "\n\n## Next step"
    elif case == "question_colon":
        choice["question"] = "Pick the one that matters most:"
    elif case == "desc_colon":
        choice["options"][0]["description"] = "Best when speed matters:"
    reply = prose + "\n\n[[choice]]\n" + json.dumps(choice, indent=2) + "\n[[/choice]]"
    with app.test_request_context():
        assert ai_agent._sanitize_assistant_numeric_claims(
            reply, session={}, user_id=team["owner"].id, thread_id="none",
        ) == reply


@pytest.mark.parametrize("suffix", ["", "\n\n## Next step\n\n" + CHOICE_ONLY])
def test_heading_without_supported_body_is_removed(app, db, team, suffix):
    from app.routes import ai_agent

    with app.test_request_context():
        reply = ai_agent._sanitize_assistant_numeric_claims(
            "Reliability matters.\n\n## Payback\nTakes 5 minutes." + suffix,
            session={}, user_id=team["owner"].id, thread_id="none",
        )
    assert reply == ("Reliability matters." + suffix)


@pytest.mark.parametrize("requirement,logged", [
    ("new", "new"), ("existing", "existing"), (None, "missing"), ("private words", "other"),
])
def test_rubric_retry_is_logged_without_any_words(app, caplog, requirement, logged):
    from app.routes.ai_agent import _ToolRoundRecovery

    choice = {"question": "private words?", "options": [{"label": "private words"}]}
    if requirement:
        choice["rubric_requirement"] = requirement
    reply = "private words\n[[choice]]\n" + json.dumps(choice) + "\n[[/choice]]"
    with app.test_request_context(), caplog.at_level("WARNING"):
        assert _ToolRoundRecovery(1000).rubric_followup(reply, {}, [], True)
    entries = [r.getMessage() for r in caplog.records if "rubric retry" in r.getMessage()]
    assert entries == [f"ai_agent rubric retry | requirement={logged} options=True can_save=True"]
