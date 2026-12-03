"""PostgreSQL journeys: a modern conversation turn reserves at the model it uses, and refusals say why.

The staging demo account (Dec 3 2026) had 114.79 credits, and its Sonnet turn
was refused because the first hold was priced at Opus (126 credits). The
refusal also called the balance used up ("monthly thinking power"). Here:

* an Orbit (Sonnet) turn holds Sonnet's price and is charged its delivered usage;
* a Titan (Opus) turn the balance cannot start is refused with both amounts,
  writes no hold, and a retry of the same request charges nothing;
* an empty balance keeps the monthly-limit answer.

No provider is called (the I4 journey fakes).
"""

import uuid

import pytest
import sqlalchemy as sa

from app import billing_runtime_ai
from app import billing_runtime_policies as policies
from app.models import AIOperation
from app.models_billing_phase12 import AIBillingOperation
from tests import test_billing_i4_journeys as i4
from tests.test_billing_i4_journeys import CONTINUE_URL, _history, _operations, _script, _spendable
from tests.test_billing_i4_journeys import _no_rate_limits, modern  # noqa: F401  (fixtures)

pytestmark = i4.pytestmark

SONNET, OPUS = "claude-sonnet-5", "claude-opus-4-8"
# Sonnet at its list ratio; Opus priced far above the Free allowance so Titan cannot start.
RULES = {**i4.RULES, "pricing": {"rates": [
    {"provider": "anthropic", "model": SONNET, "input_rate": "3", "output_rate": "15"},
    {"provider": "anthropic", "model": OPUS, "input_rate": "50", "output_rate": "250"},
], "source_reference": "model-reservation-test"}}
# The first hold: 2,000 input and 1,000 output tokens at 3,600,000 units per USD.
SONNET_HOLD = 75_600  # (2000 x $3 + 1000 x $15) / 1M = $0.021
OPUS_HOLD = 1_260_000  # (2000 x $50 + 1000 x $250) / 1M = $0.35
# FakeClient reports 11 input and 7 output tokens: (11 x $3 + 7 x $15) / 1M = $0.000138.
SONNET_CHARGE = 497


@pytest.fixture
def priced(app, db, modern, monkeypatch):
    # A configured key, as on staging: routing then names the model the reply uses (no provider is called).
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "test-key-not-real")
    policies.install_test_policies(db.session, rules=RULES, approval_reference="model-reservation-test")
    db.session.commit()
    return modern


def _turn(client, modern, *, model_type, key=None, message="Should we bid?"):
    headers = dict(modern["headers"])
    if key:
        headers["X-Jaspen-Idempotency-Key"] = key
    return client.post(CONTINUE_URL, headers=headers,
                       json={"thread_id": modern["thread"], "message": message, "model_type": model_type})


def test_a_sonnet_turn_holds_sonnet_and_is_charged_its_delivered_usage(client, db, priced, monkeypatch):
    _script(monkeypatch)
    before, _held = _spendable(db.session, priced["account"])
    assert SONNET_HOLD < before < OPUS_HOLD  # the Free allowance covers Sonnet's hold, not Opus's
    response = _turn(client, priced, model_type="orbit")
    assert response.status_code == 200, response.get_json()
    [operation] = _operations(db.session, priced["org"])
    assert (operation.initial_hold_credits, operation.charged_credits, operation.absorbed_credits) == (
        SONNET_HOLD, SONNET_CHARGE, 0)
    after, held = _spendable(db.session, priced["account"])
    assert (before - after, held) == (SONNET_CHARGE, 0)


def test_a_turn_the_balance_cannot_start_says_what_it_needs_and_what_is_left(client, db, priced, monkeypatch):
    _script(monkeypatch)
    before, _held = _spendable(db.session, priced["account"])
    response = _turn(client, priced, model_type="titan", key="titan-1")
    body = response.get_json()
    assert response.status_code == 402, body
    assert (body["code"], body["required_credits"], body["available_credits"]) == (
        "insufficient_credits", OPUS_HOLD / 1000, before / 1000)
    assert body["credits_remaining"] == before / 1000
    assert "1,260 credits" in body["error"] and "monthly" not in body["error"]
    assert not {"provider_cost_usd", "cost_usd"} & set(body)
    # The refusal names the real renewal (the period end), after the period start it still carries.
    assert body["cycle_renews_at"] > body["cycle_reset_at"]
    assert not _operations(db.session, priced["org"])  # no hold was written
    # A retry of the same request replays the refusal and its amounts; nothing is charged or held.
    again = _turn(client, priced, model_type="titan", key="titan-1")
    assert (again.status_code, again.get_json()["code"], again.get_json()["required_credits"]) == (
        402, "insufficient_credits", OPUS_HOLD / 1000)
    assert _spendable(db.session, priced["account"]) == (before, 0)
    # The same balance still starts a Sonnet turn.
    assert _turn(client, priced, model_type="orbit").status_code == 200


def test_an_empty_balance_keeps_the_monthly_thinking_power_answer(client, db, priced, monkeypatch):
    from app.billing_cutover import modern_context
    from app.routes import ai_agent

    context = modern_context(db.session, family="ai_reservation", organization_id=priced["org"].id)

    def refuse(*_a, **_k):
        raise billing_runtime_ai.ModernOperationRefused(
            "credit_exhausted", billing_context=context, required_credits=SONNET_HOLD, available_credits=0)

    monkeypatch.setattr(ai_agent, "_submit_modern_conversation_turn", refuse)
    response = _turn(client, priced, model_type="orbit")
    body = response.get_json()
    assert response.status_code == 402, body
    assert (body["code"], body["available_credits"], body["credits_remaining"]) == (
        "thinking_power_exhausted", 0, 0)
    assert body["error"].startswith("You've reached your monthly thinking power")


def test_the_refusal_facts_are_kept_on_the_claimed_operation(client, db, priced, monkeypatch):
    _script(monkeypatch)
    _turn(client, priced, model_type="titan", key=f"titan-{uuid.uuid4().hex[:6]}")
    db.session.rollback()
    [claim] = db.session.execute(sa.select(AIOperation).where(
        AIOperation.organization_id == priced["org"].id, AIOperation.error_code == "credit_exhausted")).scalars()
    assert claim.metadata_json["credit_refusal"]["required_credits"] == OPUS_HOLD
    assert not db.session.execute(sa.select(AIBillingOperation).where(
        AIBillingOperation.operation_id == claim.id)).first()


def test_a_refused_request_leaves_no_unanswered_message_and_its_retry_none_either(client, db, priced, monkeypatch):
    _script(monkeypatch)
    before = _history(db.session, priced["thread"])
    assert _turn(client, priced, model_type="titan", key="refused-1", message="Approve this rubric").status_code == 402
    assert _history(db.session, priced["thread"]) == before
    assert _turn(client, priced, model_type="titan", key="refused-1", message="Approve this rubric").status_code == 402
    assert _history(db.session, priced["thread"]) == before  # the replayed refusal saves nothing either
    # The audit row is kept: one claimed operation records the refusal.
    db.session.rollback()
    refusals = db.session.execute(sa.select(AIOperation).where(
        AIOperation.organization_id == priced["org"].id, AIOperation.error_code == "credit_exhausted")).scalars().all()
    assert len(refusals) == 1
    # A request that can run saves the message and its reply.
    assert _turn(client, priced, model_type="orbit", message="Approve this rubric").status_code == 200
    assert _history(db.session, priced["thread"])[len(before)] == "Approve this rubric"


def test_a_request_that_cannot_be_saved_leaves_no_claim_and_no_hold(client, db, priced, monkeypatch):
    from app.routes import ai_agent
    _script(monkeypatch)
    monkeypatch.setattr(ai_agent, "_save_turn_project", lambda *_a, **_k: False)
    before, _held = _spendable(db.session, priced["account"])
    response = _turn(client, priced, model_type="orbit", key="unsaved-1")
    assert response.status_code >= 400, response.get_json()
    assert _spendable(db.session, priced["account"]) == (before, 0)
    assert not _operations(db.session, priced["org"])
    db.session.rollback()
    assert not db.session.execute(sa.select(AIOperation).where(
        AIOperation.organization_id == priced["org"].id, AIOperation.status == "started")).first()
