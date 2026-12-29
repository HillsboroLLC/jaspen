"""A chat turn stopped mid-way because the account cannot pay for its next AI call (Dec 4 2026).

The operation budget refuses a later provider call once the turn's recorded cost reaches what the
account can pay. That stop used to be treated as a provider failure: the turn tried the other routes
and the member saw "Jaspen's analysis is unavailable right now. Your message is saved. Try again."
with a Retry button, which could only fail the same way. Now:

* the turn does not fail over to another route (it could not be paid for either);
* the member gets the existing out-of-credits answer with both amounts, and no Retry;
* the member's message stays saved, exactly as after a provider outage, with the answer after it;
* nothing is charged.

A stop after a completed scorecard keeps its approved confirmation (test_credit_stop_confirmation.py).
"""

import uuid

import pytest

from app.billing_ai_operations import OperationCreditLimitError
from app.billing_runtime_ai import ModernOperationRefused
from tests.test_conversation_start import START_URL, _signup, _sse_events

# Ledger units (1,000 per displayed credit): the Dec 4 staging case, 195.4 needed and 139.9 left.
REQUIRED = 195_441
AVAILABLE = 139_876
CREDIT_MESSAGE = ("This request needs at least 195.4 credits of thinking power, and you have 139.9 left. "
                  "Add credits, upgrade, or wait for your reset.")


def _limit_stop():
    return OperationCreditLimitError("the operation's recorded cost reaches what the account can pay; "
                                     "no further provider call starts",
                                     required_credits=REQUIRED, available_credits=AVAILABLE)


def _wrapped(stop):
    """As the provider adapter surfaces it: raised from inside the call observer."""
    try:
        raise stop
    except Exception as inner:
        try:
            raise RuntimeError("provider call refused") from inner
        except RuntimeError as outer:
            return outer


def _two_routes(monkeypatch, attempts, stop):
    from app.routes import ai_agent

    routes = [{"provider": "anthropic", "model_key": "claude_sonnet", "model": "claude-sonnet-5"},
              {"provider": "gemini", "model_key": "gemini_pro", "model": "gemini-3.8-flash"}]
    monkeypatch.setattr(ai_agent, "_conversation_route_plan", lambda *a, **k: {
        "routes": routes, "legacy_routes": routes, "decision": {}, "signals": {}})

    def refused(*_a, **_k):
        attempts.append("anthropic")
        raise _wrapped(stop)

    def other(*_a, **_k):
        attempts.append("gemini")
        raise AssertionError("a credit stop must not fail over")

    return ai_agent, refused, other


@pytest.mark.parametrize("stop", [_limit_stop(), ModernOperationRefused(
    "credit_exhausted", required_credits=REQUIRED, available_credits=AVAILABLE)])
def test_a_streamed_turn_does_not_fail_over_after_a_credit_stop(app, monkeypatch, stop):
    from app.billing_runtime_ai import is_credit_stop

    attempts = []
    ai_agent, refused, other = _two_routes(monkeypatch, attempts, stop)

    def refused_stream(*a, **k):
        refused()
        yield {}

    monkeypatch.setattr(ai_agent, "_stream_assistant_reply_events_anthropic", refused_stream)
    monkeypatch.setattr(ai_agent, "_stream_assistant_reply_events_gemini", other)
    with app.test_request_context():
        with pytest.raises(Exception) as raised:
            list(ai_agent._stream_assistant_reply_events("Here is more context", [], {}, {}, state={}))
    assert is_credit_stop(raised.value)
    assert not isinstance(raised.value, ai_agent.ConversationProviderUnavailable)
    assert attempts == ["anthropic"]


def test_a_json_turn_does_not_fail_over_after_a_credit_stop(app, monkeypatch):
    from app.billing_runtime_ai import is_credit_stop

    attempts = []
    ai_agent, refused, other = _two_routes(monkeypatch, attempts, _limit_stop())
    monkeypatch.setattr(ai_agent, "_generate_assistant_reply_anthropic", refused)
    monkeypatch.setattr(ai_agent, "_generate_assistant_reply_gemini", other)
    with app.test_request_context():
        with pytest.raises(Exception) as raised:
            ai_agent._generate_assistant_reply("Here is more context", [], {}, {})
    assert is_credit_stop(raised.value)
    assert not isinstance(raised.value, ai_agent.ConversationProviderUnavailable)
    assert attempts == ["anthropic"]


def test_the_credit_stop_answer_states_both_amounts_and_offers_no_retry(app, test_user):
    from app.routes import ai_agent

    with app.test_request_context():
        body = ai_agent._credit_stop_failure_payload(test_user, _wrapped(_limit_stop()), "thread_x")
    assert body["code"] == "insufficient_credits"
    assert body["error"] == CREDIT_MESSAGE
    assert body["message_saved"] is True and body["thread_id"] == "thread_x"
    assert "retryable" not in body and "action" not in body
    assert ai_agent.ANALYSIS_UNAVAILABLE_MESSAGE not in str(body)


def test_a_credit_stop_with_an_empty_balance_keeps_the_monthly_answer(app, test_user):
    from app.routes import ai_agent

    stop = OperationCreditLimitError("stop", required_credits=REQUIRED, available_credits=0)
    with app.test_request_context():
        body = ai_agent._credit_stop_failure_payload(test_user, stop, "thread_x")
    assert body["code"] == "thinking_power_exhausted"
    assert "retryable" not in body


class TestTheMemberSeesTheCreditAnswer:
    def _stop_mid_turn(self, monkeypatch):
        from app.routes import ai_agent

        def stopped(*_a, **_k):
            yield {"type": "delta", "text": ""}
            raise _wrapped(_limit_stop())

        monkeypatch.setattr(ai_agent, "_stream_assistant_reply_events", stopped)
        monkeypatch.setattr(ai_agent, "_generate_assistant_reply",
                            lambda *a, **k: (_ for _ in ()).throw(_wrapped(_limit_stop())))

    def test_a_streamed_turn_answers_with_the_credit_message_and_keeps_the_message(
            self, client, db, monkeypatch):
        from app.models import User, UsageEvent
        from app.routes.sessions import load_user_sessions

        user_id = _signup(client)["user"]["id"]
        credits_before = User.query.get(user_id).credits_remaining
        self._stop_mid_turn(monkeypatch)
        thread_id = f"thread_{uuid.uuid4().hex[:16]}"
        message = "Let's add more context: my premium is $350 a month and the deductible is $4,000."

        response = client.post(f"{START_URL}?stream=true", json={"message": message, "thread_id": thread_id})
        assert response.status_code == 200
        errors = [event for event in _sse_events(response) if event.get("type") == "error"]
        assert len(errors) == 1
        failure = errors[0]
        assert failure["code"] == "insufficient_credits"
        assert failure["error"] == CREDIT_MESSAGE
        assert "retryable" not in failure and "action" not in failure

        stored = load_user_sessions(user_id)[thread_id]
        assert [e["content"] for e in stored["chat_history"] if e["role"] == "user"] == [message]
        # Dec 28 2026: the answer is saved with the message, so it is still there after a reload.
        [answer] = [e for e in stored["chat_history"] if e["role"] == "assistant"]
        assert answer["content"] == "" and answer["artifact"]["type"] == "status"
        assert answer["artifact"]["data"] == {"tone": "error", "message": CREDIT_MESSAGE, "retry_message": None}
        db.session.expire_all()
        assert User.query.get(user_id).credits_remaining == credits_before
        assert UsageEvent.query.filter_by(thread_id=thread_id).one().credits_charged == 0

    def test_a_json_turn_answers_402_with_the_credit_message(self, client, db, monkeypatch):
        _signup(client)
        self._stop_mid_turn(monkeypatch)
        thread_id = f"thread_{uuid.uuid4().hex[:16]}"

        response = client.post(START_URL, json={"message": "More context for the decision.", "thread_id": thread_id})
        assert response.status_code == 402, response.get_data(as_text=True)
        body = response.get_json()
        assert body["code"] == "insufficient_credits" and body["error"] == CREDIT_MESSAGE
        assert body["message_saved"] is True

    def test_a_provider_outage_keeps_its_retry_answer(self, client, db, monkeypatch):
        from app.routes import ai_agent

        _signup(client)
        monkeypatch.setattr(ai_agent, "_resolve_governed_routes", lambda *_a, **_k: ([], {}))
        response = client.post(f"{START_URL}?stream=true", json={
            "message": "Evaluate this decision.", "thread_id": f"thread_{uuid.uuid4().hex[:16]}"})
        failure = _sse_events(response)[0]
        assert failure["code"] == "analysis_unavailable"
        assert failure["action"] == {"type": "retry", "label": "Retry"}
