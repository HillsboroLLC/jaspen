"""Insights extraction against real AI reply failure patterns (tests/ai_reply_patterns.py).

Customer journey: a detailed decision message is turned into the Insights
checklist. A readable reply is saved on the first attempt; an unreadable one
(cut off at the token cap, malformed, not an object) gets exactly one retry
with more room under a distinct idempotency key; if that is unreadable too,
whatever was saved is kept. Provider, credit and persistence failures are
never retried. Quotes must still come from the customer's own words.
"""

import pytest

from app import knowledge_signals as ks
from tests import ai_reply_patterns as replies
from tests.test_knowledge_confidence_and_title import _agent, _load, _refresh, _seed


def _seed_health_decision(user_id, tid, **extra):
    from app.routes.sessions import load_user_sessions, save_user_sessions
    _seed(user_id, tid, **extra)
    sessions = load_user_sessions(user_id)
    sessions[tid]["chat_history"] += [
        {"role": "user", "content": replies.HEALTH_INSURANCE_EVIDENCE},
        {"role": "assistant", "content": "Thanks, that is detailed."},
    ]
    assert save_user_sessions(user_id, sessions)


PAYLOAD = {"signals": replies.HEALTH_INSURANCE_SIGNALS, "title": "Employer insurance vs. self-pay"}


def _install(monkeypatch, *items):
    operation = replies.scripted_text_operation(*items)
    monkeypatch.setattr(_agent(), "execute_customer_text_operation", operation)
    return operation


def test_extraction_has_room_for_a_detailed_message_and_asks_for_short_quotes(
    client, auth_headers, test_user, monkeypatch,
):
    operation = _install(monkeypatch, replies.complete(PAYLOAD))
    _seed_health_decision(test_user.id, "rp-room")
    _refresh(client, auth_headers, "rp-room")
    assert len(operation.calls) == 1
    call = operation.calls[0]
    assert call["max_tokens"] == _agent().KNOWLEDGE_REFRESH_MAX_TOKENS >= 2000
    assert call["model_type"] == "pluto"
    assert "shortest excerpt, copied character for character" in call["messages"][0]["content"]


@pytest.mark.parametrize("pattern", replies.READABLE)
def test_a_readable_reply_is_saved_on_the_first_attempt(client, auth_headers, test_user, monkeypatch, pattern):
    operation = _install(monkeypatch, replies.PATTERNS[pattern](PAYLOAD))
    tid = f"rp-readable-{pattern}"
    _seed_health_decision(test_user.id, tid)
    body = _refresh(client, auth_headers, tid)
    assert len(operation.calls) == 1
    assert body["confidence"] == 100
    saved = _load(test_user.id, tid)["knowledge_signals"]["signals"]
    assert {s["id"] for s in saved} == {s["id"] for s in replies.HEALTH_INSURANCE_SIGNALS}
    assert all(s["source"] == "user_stated" for s in saved)


@pytest.mark.parametrize("pattern", replies.UNREADABLE)
def test_an_unreadable_reply_is_retried_once_with_more_room(client, auth_headers, test_user, monkeypatch, pattern):
    operation = _install(monkeypatch, replies.PATTERNS[pattern](PAYLOAD), replies.complete(PAYLOAD))
    tid = f"rp-retry-{pattern}"
    _seed_health_decision(test_user.id, tid)
    res = client.post(f"/api/v1/ai-agent/threads/{tid}/knowledge/refresh",
                      headers={**auth_headers, "X-Jaspen-Idempotency-Key": "refresh-1"}, json={})
    assert res.status_code == 200, res.get_json()
    assert [call["max_tokens"] for call in operation.calls] == [
        _agent().KNOWLEDGE_REFRESH_MAX_TOKENS, _agent().KNOWLEDGE_REFRESH_RETRY_MAX_TOKENS,
    ]
    # The retry is its own operation, never a replay of the unreadable reply.
    assert operation.calls[0]["idempotency_key"] is None
    assert operation.calls[1]["idempotency_key"] == "refresh-1:unreadable-retry"
    assert res.get_json()["confidence"] == 100


def test_a_retry_without_a_request_key_disables_replay(client, auth_headers, test_user, monkeypatch):
    operation = _install(monkeypatch, replies.truncated(PAYLOAD), replies.complete(PAYLOAD))
    _seed_health_decision(test_user.id, "rp-nokey")
    _refresh(client, auth_headers, "rp-nokey")
    assert operation.calls[1]["idempotency_key"] is False


@pytest.mark.parametrize("pattern", replies.UNREADABLE)
def test_two_unreadable_replies_keep_what_was_saved(client, auth_headers, test_user, monkeypatch, pattern):
    from tests.test_knowledge_confidence_and_title import SIGNALS
    operation = _install(monkeypatch, replies.PATTERNS[pattern](PAYLOAD))
    tid = f"rp-twice-{pattern}"
    saved = ks.build_record(SIGNALS, "old-fingerprint", "2026-12-01T00:00:00")
    _seed_health_decision(test_user.id, tid, knowledge_signals=saved, name_source="user", name="Health plan")
    body = _refresh(client, auth_headers, tid)
    assert len(operation.calls) == 2  # one retry, never a loop
    assert body["confidence"] == 25
    assert _load(test_user.id, tid)["knowledge_signals"]["fingerprint"] == "old-fingerprint"


@pytest.mark.parametrize("failure", [RuntimeError("provider down"), RuntimeError("credits exhausted")])
def test_operation_failures_are_not_retried(client, auth_headers, test_user, monkeypatch, failure):
    operation = _install(monkeypatch, failure)
    _seed_health_decision(test_user.id, "rp-refused")
    _refresh(client, auth_headers, "rp-refused")
    assert len(operation.calls) == 1


def test_a_failed_save_is_reported_and_writes_nothing(client, auth_headers, test_user, monkeypatch):
    """A persistence failure is never swallowed or reported as success (existing behavior)."""
    _install(monkeypatch, replies.complete(PAYLOAD))

    def failed_save(*_args, **_kwargs):
        raise RuntimeError("save failed")

    monkeypatch.setattr(_agent(), "_save_knowledge_record", failed_save)
    _seed_health_decision(test_user.id, "rp-save-failed")
    res = client.post("/api/v1/ai-agent/threads/rp-save-failed/knowledge/refresh", headers=auth_headers, json={})
    assert res.status_code == 500
    assert not _load(test_user.id, "rp-save-failed").get("knowledge_signals")


def test_quotes_not_in_the_customers_words_are_not_captured(client, auth_headers, test_user, monkeypatch):
    invented = [{**replies.HEALTH_INSURANCE_SIGNALS[0], "evidence_quote": "I run marathons every month"},
                *replies.HEALTH_INSURANCE_SIGNALS[1:]]
    _install(monkeypatch, replies.complete({"signals": invented}))
    _seed_health_decision(test_user.id, "rp-grounded")
    _refresh(client, auth_headers, "rp-grounded")
    saved = {s["id"]: s for s in _load(test_user.id, "rp-grounded")["knowledge_signals"]["signals"]}
    assert not saved.get("user_health", {}).get("captured")


def test_an_empty_record_recovers_every_earlier_message_on_the_next_refresh(
    client, auth_headers, test_user, monkeypatch,
):
    """After every extraction failed, nothing is saved, so the next refresh reads
    all earlier customer evidence; nothing has to be repeated."""
    operation = _install(monkeypatch, replies.complete(PAYLOAD))
    _seed_health_decision(test_user.id, "rp-recover")
    _refresh(client, auth_headers, "rp-recover")
    prompt = operation.calls[0]["messages"][0]["content"]
    for fact in ("$1,800 a year out of pocket", "$7,000 set aside", "I weigh costs and risk equally"):
        assert fact in prompt
