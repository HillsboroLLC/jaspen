"""Confidence is computed by code from the AI's signals and stays put across
reloads; a conversation has one title, named once by the AI and changed only
by a rename."""

import json
import sys

import pytest

from app import knowledge_signals as ks
from app.conversation_title import (
    MAX_TITLE_WORDS,
    apply_ai_title,
    clean_title,
    display_title,
    fallback_title,
    name_source,
    set_start_title,
)


def _agent():
    return sys.modules['app.routes.ai_agent']


HISTORY = [
    {'role': 'user', 'content': "I'm questioning whether employer-sponsored health insurance is worth it versus paying cash. I weigh costs and risk equally."},
    {'role': 'assistant', 'content': 'Let us look at your premiums, expected care and risk tolerance.'},
]

SIGNALS = [
    {'id': 'weighting', 'label': 'Weighting: financial vs. risk', 'captured': True, 'value_summary': 'Balanced',
     'evidence_quote': 'I weigh costs and risk equally'},
    {'id': 'premium', 'label': 'Employer premium & deductible', 'captured': False, 'hint': 'Share it.'},
    {'id': 'age', 'label': 'Age, conditions, dependents', 'captured': False, 'hint': 'Share it.'},
    {'id': 'costs', 'label': 'Past medical costs', 'captured': False, 'hint': 'Share it.'},
]


# --- confidence ---------------------------------------------------------------

def test_confidence_is_the_captured_share_and_repeatable():
    assert ks.signals_confidence(SIGNALS) == 25
    assert all(ks.signals_confidence(SIGNALS) == 25 for _ in range(5))
    assert ks.signals_confidence([]) == 0


def test_model_written_confidence_is_never_trusted():
    record = ks.saved_record({'knowledge_signals': {'signals': SIGNALS, 'confidence': 35}})
    assert record['confidence'] == 25


def test_fingerprint_changes_only_with_the_conversation():
    fp = ks.conversation_fingerprint(HISTORY)
    assert fp == ks.conversation_fingerprint([dict(m) for m in HISTORY])
    assert fp != ks.conversation_fingerprint(HISTORY + [{'role': 'user', 'content': 'More.'}])


def test_signals_are_normalized():
    signals = ks.normalize_signals(SIGNALS + [{'id': 'weighting', 'label': 'dup', 'captured': True}, {'label': ''}, 'x'])
    assert [s['id'] for s in signals] == ['weighting', 'premium', 'age', 'costs']


# --- title ----------------------------------------------------------------------

@pytest.mark.parametrize('value', [
    "I'm questioning whether employer-sponsored health insurance is worth it versus paying cash and saving.",
    'Should we expand into the Denver market next year or wait?',
    'a b c d e f g h i j',
])
def test_titles_are_short_and_end_on_a_real_word(value):
    title = fallback_title(value)
    words = title.split()
    assert 1 <= len(words) <= MAX_TITLE_WORDS
    assert words[-1].lower().strip('.,') not in {'is', 'the', 'and', 'or', 'whether', 'of', 'to', 'a'}


def test_ai_title_is_applied_once_and_a_rename_wins():
    session = {'chat_history': HISTORY}
    set_start_title(session, None, HISTORY[0]['content'])
    assert name_source(session) == 'auto'
    assert apply_ai_title(session, '"Employer health insurance vs. self-pay"')
    assert session['name'] == 'Employer health insurance vs. self-pay'
    assert not apply_ai_title(session, 'Something else entirely')
    session['name'], session['name_source'] = 'My own name', 'user'
    assert not apply_ai_title(session, 'Another title')
    assert display_title(session) == 'My own name'


def test_unusable_ai_title_is_rejected():
    session = {'chat_history': HISTORY}
    set_start_title(session, None, HISTORY[0]['content'])
    assert not apply_ai_title(session, 'Untitled')
    assert not apply_ai_title(session, '')
    assert name_source(session) == 'auto'


def test_older_threads_keep_chosen_names_and_shorten_derived_ones():
    derived = {'name': HISTORY[0]['content'][:60], 'chat_history': HISTORY}
    assert name_source(derived) == 'auto'
    assert len(display_title(derived).split()) <= MAX_TITLE_WORDS
    chosen = {'name': 'Health plan decision', 'chat_history': HISTORY}
    assert name_source(chosen) == 'user'
    assert display_title(chosen) == 'Health plan decision'


def test_clean_title_caps_words():
    assert len(clean_title('one two three four five six seven eight nine').split()) == MAX_TITLE_WORDS


# --- endpoint -------------------------------------------------------------------

def _seed(user_id, tid, **extra):
    from app.routes.sessions import save_user_sessions
    session = {
        'session_id': tid, 'user_id': user_id, 'status': 'in_progress',
        'name': HISTORY[0]['content'][:60], 'chat_history': list(HISTORY), **extra,
    }
    assert save_user_sessions(user_id, {tid: session})


def _load(user_id, tid):
    from app.routes.sessions import load_user_sessions
    return load_user_sessions(user_id)[tid]


@pytest.fixture
def ai_calls(monkeypatch):
    calls = []
    reply = {'signals': SIGNALS, 'confidence': 91, 'title': 'Employer health insurance vs. self-pay'}

    def _text_operation(*_args, **kwargs):
        calls.append(kwargs.get('messages'))
        return json.dumps(reply), {}, None

    monkeypatch.setattr(_agent(), 'execute_customer_text_operation', _text_operation)
    return calls


def _refresh(client, auth_headers, tid):
    res = client.post(f'/api/v1/ai-agent/threads/{tid}/knowledge/refresh', headers=auth_headers, json={})
    assert res.status_code == 200, res.get_json()
    return res.get_json()


def test_refresh_computes_confidence_names_once_and_reload_is_free(client, auth_headers, test_user, ai_calls):
    tid = 'kc-stable'
    _seed(test_user.id, tid)
    first = _refresh(client, auth_headers, tid)
    assert first['confidence'] == 25  # computed, not the model's 91
    assert first['title'] == 'Employer health insurance vs. self-pay'
    assert len(ai_calls) == 1

    for _ in range(3):
        again = _refresh(client, auth_headers, tid)
        assert again == first
    assert len(ai_calls) == 1  # unchanged conversation: no AI call

    stored = _load(test_user.id, tid)
    assert stored['name_source'] == 'ai'
    assert stored['knowledge_signals']['fingerprint'] == ks.conversation_fingerprint(HISTORY)

    thread = client.get(f'/api/v1/ai-agent/threads/{tid}', headers=auth_headers).get_json()
    assert thread['thread']['name'] == 'Employer health insurance vs. self-pay'
    assert thread['session']['knowledge_signals']['confidence'] == 25


def test_refresh_reruns_only_after_the_conversation_changes(client, auth_headers, test_user, ai_calls):
    from app.routes.sessions import load_user_sessions, save_user_sessions
    tid = 'kc-changed'
    _seed(test_user.id, tid)
    _refresh(client, auth_headers, tid)
    sessions = load_user_sessions(test_user.id)
    sessions[tid]['chat_history'].append({'role': 'user', 'content': 'My premium is $300 a month.'})
    assert save_user_sessions(test_user.id, sessions)
    _refresh(client, auth_headers, tid)
    assert len(ai_calls) == 2
    # The title was already named; the second call does not ask for one.
    assert '"title"' not in ai_calls[1][0]['content']


def test_failed_extraction_keeps_what_was_saved(client, auth_headers, test_user, monkeypatch):
    tid = 'kc-failed'
    saved = ks.build_record(SIGNALS, 'old-fingerprint', '2026-12-01T00:00:00')
    _seed(test_user.id, tid, knowledge_signals=saved, name_source='user', name='Health plan')

    def _boom(*_a, **_k):
        raise RuntimeError('provider down')

    monkeypatch.setattr(_agent(), 'execute_customer_text_operation', _boom)
    body = _refresh(client, auth_headers, tid)
    assert body['confidence'] == 25
    assert body['title'] == 'Health plan'
    assert _load(test_user.id, tid)['knowledge_signals']['fingerprint'] == 'old-fingerprint'


def test_legacy_record_is_adopted_without_an_ai_call(client, auth_headers, test_user, ai_calls):
    tid = 'kc-legacy'
    _seed(test_user.id, tid, name='Health plan',
          knowledge_signals={'signals': SIGNALS, 'confidence': 35})
    body = _refresh(client, auth_headers, tid)
    assert body['confidence'] == 25
    assert ai_calls == []


def test_user_rename_survives_refresh(client, auth_headers, test_user, ai_calls):
    tid = 'kc-rename'
    _seed(test_user.id, tid)
    _refresh(client, auth_headers, tid)
    thread = client.get(f'/api/v1/ai-agent/threads/{tid}', headers=auth_headers).get_json()
    revision = thread['session'].get('revision')
    res = client.patch(f'/api/v1/ai-agent/threads/{tid}', headers=auth_headers,
                       json={'name': 'Our health plan call', 'base_revision': revision})
    assert res.status_code == 200, res.get_json()
    body = _refresh(client, auth_headers, tid)
    assert body['title'] == 'Our health plan call'
    assert _load(test_user.id, tid)['name_source'] == 'user'


def test_refresh_retains_evidence_and_uses_late_user_facts(client, auth_headers, test_user, ai_calls, monkeypatch):
    from app.routes.sessions import load_user_sessions, save_user_sessions

    tid = 'kc-late-evidence'
    _seed(test_user.id, tid)
    assert _refresh(client, auth_headers, tid)['confidence'] == 25
    late_fact = 'My dependent has no recurring prescriptions.'

    def append(message):
        sessions = load_user_sessions(test_user.id)
        sessions[tid]['chat_history'].append({'role': 'user', 'content': message})
        assert save_user_sessions(test_user.id, sessions)

    append('Here is more background. ' * 360)
    append(late_fact)

    def provider(response):
        def extract(*_args, **kwargs):
            ai_calls.append(kwargs['messages'])
            return json.dumps(response), {}, None
        monkeypatch.setattr(_agent(), 'execute_customer_text_operation', extract)

    provider({'signals': [
        {'id': 'age', 'label': 'Age, conditions, dependents', 'captured': True,
         'value_summary': 'No recurring prescriptions', 'evidence_quote': late_fact},
        {'id': 'weighting', 'label': 'Weighting: financial vs. risk', 'captured': False},
        {'id': 'premium', 'label': 'Employer premium & deductible', 'captured': True,
         'value_summary': 'Estimated $400 premium', 'evidence_quote': 'Hypothetical premium is $400.'},
    ]})
    captured = _refresh(client, auth_headers, tid)
    assert late_fact in ai_calls[-1][0]['content']
    assert captured['confidence'] == 50
    assert {s['id'] for s in captured['signals'] if s['captured']} == {'weighting', 'age'}
    assert next(s for s in captured['signals'] if s['id'] == 'age')['source'] == 'user_stated'
    assert _refresh(client, auth_headers, tid) == captured
    assert len(ai_calls) == 2

    correction = 'Actually, my dependent has one recurring prescription.'
    append(correction)
    provider({'signals': [{'id': 'age', 'label': 'Age, conditions, dependents',
                            'captured': True, 'value_summary': 'One recurring prescription',
                            'evidence_quote': correction}]})
    updated = _refresh(client, auth_headers, tid)
    assert updated['confidence'] == 50
    assert next(s for s in updated['signals'] if s['id'] == 'age')['value_summary'] == 'One recurring prescription'
    assert _load(test_user.id, tid)['knowledge_signals']['signals'] == updated['signals']
    briefing = _agent()._readiness_phase_prompt_suffix({'overall': {'percent': 12}}, _load(test_user.id, tid)['knowledge_signals'])
    assert 'One recurring prescription' in briefing and '"confidence":50' in briefing
