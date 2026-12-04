"""A scorecard that completed is confirmed when the closing explanation is refused for credits (Dec 3 2026).

When the turn's scoring step succeeded but the AI's closing explanation could not start because the account
could not pay for it, the user used to see an empty assistant message above the scorecard. Now:

* the reply is a deterministic confirmation with each completed scorecard's title and overall score;
* no further AI call is made for it;
* any words the AI already wrote stand;
* every other stop (a provider error, a failed or blocked scoring step) keeps its own behavior.
"""

import sys
from types import SimpleNamespace

import pytest

from app.billing_ai_operations import OperationCreditLimitError
from app.billing_runtime_ai import ModernOperationRefused


def agent():
    return sys.modules['app.routes.ai_agent']


SCORED = {
    'ok': True, 'tool': 'generate_scorecard', 'confirmation': "Generated scorecard 'Boulder Second Location' (72).",
    'scorecard': {'name': 'Boulder Second Location', 'project_name': 'Boulder Second Location', 'jaspen_score': 71.6},
    'artifact': {'type': 'scorecard', 'data': {'name': 'Boulder Second Location', 'jaspen_score': 71.6}},
}
CONFIRMATION = 'Scorecard complete: Boulder Second Location. Overall score: 72.'


def _action(result):
    return {'tool': 'generate_scorecard', 'input': {'name': 'Boulder'}, 'result': result}


def _credit_stop():
    return OperationCreditLimitError("the next provider call's estimated cost exceeds what the account can pay")


def test_a_credit_stop_after_a_completed_scorecard_confirms_its_title_and_score():
    assert agent()._credit_stop_reply(_credit_stop(), '', [_action(SCORED)]) == CONFIRMATION
    refused = ModernOperationRefused('credit_exhausted')
    assert agent()._credit_stop_reply(refused, '  ', [_action(SCORED)]) == CONFIRMATION


def test_a_wrapped_credit_stop_is_recognized():
    try:
        try:
            raise _credit_stop()
        except OperationCreditLimitError as inner:
            raise RuntimeError('provider wrapper') from inner
    except RuntimeError as outer:
        assert agent()._credit_stop_reply(outer, '', [_action(SCORED)]) == CONFIRMATION


def test_each_completed_scorecard_is_confirmed_in_order():
    other = {**SCORED, 'scorecard': {'name': 'Denver Kiosk', 'jaspen_score': 55}}
    assert agent()._credit_stop_reply(_credit_stop(), '', [_action(SCORED), _action(other)]) == (
        CONFIRMATION + '\nScorecard complete: Denver Kiosk. Overall score: 55.')


@pytest.mark.parametrize('exc,text,actions', [
    (RuntimeError('provider down'), '', [_action(SCORED)]),                      # not a credit stop
    (ModernOperationRefused('member_concurrency'), '', [_action(SCORED)]),      # another refusal
    (_credit_stop(), 'Boulder scored 72; the margin risk drives it.', [_action(SCORED)]),  # the AI's words
    (_credit_stop(), '', [_action({'ok': False, 'failure_state': True})]),     # scoring failed
    (_credit_stop(), '', [{'tool': 'queue_scorecards', 'result': {'ok': True}}]),  # no completed scorecard
])
def test_every_other_case_keeps_its_reply(exc, text, actions):
    assert agent()._credit_stop_reply(exc, text, actions) == text


def _turn(monkeypatch, test_user, stop):
    calls = []
    tool = SimpleNamespace(content=[SimpleNamespace(type='tool_use', name='generate_scorecard', id='s',
                                                    input={'name': 'Boulder'})],
                           usage=SimpleNamespace(input_tokens=5, output_tokens=5))
    a = agent()
    monkeypatch.setattr(a, '_anthropic_api_key', lambda: 'test-key')
    monkeypatch.setattr(a, '_prepare_context_window', lambda *x, **k: ([{'role': 'user', 'content': 'Score it'}], '', {}))
    monkeypatch.setattr(a, '_build_shared_system_prompt', lambda **k: 'Test')
    monkeypatch.setattr(a, '_wbs_content_prompt_suffix', lambda *x: '')
    monkeypatch.setattr(a, '_maybe_capture_turn_undo_snapshot', lambda *x, **k: None)
    monkeypatch.setattr(a, '_execute_local_tool', lambda *x, **k: (dict(SCORED), 1))

    def provider(*_a, **k):
        calls.append(k)
        if len(calls) > 1:
            raise stop
        return tool, 'test-model'

    monkeypatch.setattr(a, '_anthropic_message_create', provider)
    return calls


def test_the_chat_turn_confirms_the_scorecard_without_another_ai_call(app, test_user, monkeypatch):
    calls = _turn(monkeypatch, test_user, _credit_stop())
    reply, usage, actions, mutations, _ = agent()._generate_assistant_reply_anthropic(
        'Score it', [{'role': 'user', 'content': 'Score it'}], {}, {'llm_model': 'test-model'},
        user=test_user, user_id=test_user.id, thread_id='credit-stop', session={}, allow_failover=True)

    assert reply == CONFIRMATION
    assert len(calls) == 2  # the scoring round and the refused closing round; nothing after
    assert (usage['degraded'], usage['error_code']) == (True, 'narration_failed')
    assert mutations[0]['success'] and actions[0]['result']['artifact']['type'] == 'scorecard'


def test_another_stop_after_scoring_still_leaves_the_cards_alone(app, test_user, monkeypatch):
    _turn(monkeypatch, test_user, RuntimeError('narration unavailable'))
    reply, *_ = agent()._generate_assistant_reply_anthropic(
        'Score it', [{'role': 'user', 'content': 'Score it'}], {}, {'llm_model': 'test-model'},
        user=test_user, user_id=test_user.id, thread_id='other-stop', session={}, allow_failover=True)
    assert reply == ''


def test_the_streamed_turn_sends_the_confirmation_once(app, test_user, monkeypatch):
    class Stream:
        def __init__(self, message):
            self.message = message
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def __iter__(self):
            return iter(())
        def get_final_message(self):
            return self.message

    tool = SimpleNamespace(content=[SimpleNamespace(type='tool_use', name='generate_scorecard', id='s',
                                                    input={'name': 'Boulder'})],
                           usage=SimpleNamespace(input_tokens=1, output_tokens=1))
    calls = []

    def provider(*_a, **k):
        calls.append(k)
        if len(calls) > 1:
            raise _credit_stop()
        return Stream(tool), 'test-model'

    a = agent()
    monkeypatch.setattr(a, '_anthropic_api_key', lambda: 'test-key')
    monkeypatch.setattr(a, '_prepare_context_window', lambda *x, **k: ([{'role': 'user', 'content': 'Score it'}], '', {}))
    monkeypatch.setattr(a, '_build_shared_system_prompt', lambda **k: 'Test')
    monkeypatch.setattr(a, '_wbs_content_prompt_suffix', lambda *x: '')
    monkeypatch.setattr(a, '_maybe_capture_turn_undo_snapshot', lambda *x, **k: None)
    monkeypatch.setattr(a, '_anthropic_message_create', provider)
    monkeypatch.setattr(a, '_execute_local_tool', lambda *x, **k: (dict(SCORED), 1))

    state = {}
    events = list(a._stream_assistant_reply_events_anthropic(
        'Score it', [{'role': 'user', 'content': 'Score it'}], {}, {'llm_model': 'test-model'},
        user=test_user, user_id=test_user.id, thread_id='stream-credit-stop', session={}, state=state))

    assert [e['text'] for e in events if e.get('type') == 'delta'] == [CONFIRMATION]
    assert state['reply'] == CONFIRMATION and len(calls) == 2
    assert state['usage']['error_code'] == 'narration_failed'
