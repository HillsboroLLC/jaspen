"""Free model policy through the real modern ledger (PostgreSQL): the model called, the hold and the charge agree.

A modern Free organization runs one governed text operation under each policy. The provider is faked; the
routing, the Phase 12 authorization (hold), the provider-call record and the settlement are the real ones.
"""
import os
from types import SimpleNamespace

import pytest

from app import billing_runtime_policies as policies
from app.ai_providers import anthropic as anthropic_provider
from app.models import User
from app.models_billing_phase12 import AIBillingOperation, AIProviderCallUsage
from tests.test_ai_provider_observer import FakeClient
from tests.test_billing_i4_journeys import RULES, _no_rate_limits, _spendable, _wait_idle, modern  # noqa: F401

pytestmark = [pytest.mark.postgres, pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="local disposable PostgreSQL is not configured")]

HAIKU, SONNET = "claude-haiku-4-5", "claude-sonnet-5"
PRICED_RULES = {
    **RULES,
    "pricing": {"rates": [
        {"provider": "anthropic", "model": SONNET, "input_rate": "2", "output_rate": "10"},
        {"provider": "anthropic", "model": HAIKU, "input_rate": "1", "output_rate": "5"},
    ], "source_reference": "free-model-policy-test"},
}
# FakeClient reports 11 input and 7 output tokens, at 3,600,000 ledger units per USD (ceiling).
CHARGE = {SONNET: 332, HAIKU: 166}
PROMPT = ("We are deciding whether to bid on a two-year facilities maintenance contract for a county school "
          "district; summarize what we know so far and what is missing.")


class TextClient(FakeClient):
    """FakeClient's usage (11 in, 7 out) with a text reply."""

    def create(self, *, model, **kwargs):
        self.sent.append(model)
        return SimpleNamespace(id="msg_1", usage=SimpleNamespace(input_tokens=11, output_tokens=7),
                               content=[SimpleNamespace(type="text", text="Summary.")], stop_reason="end_turn")


@pytest.fixture
def priced(app, db, modern, monkeypatch):
    policies.install_test_policies(db.session, rules=PRICED_RULES, approval_reference="free-model-policy-test")
    db.session.commit()
    monkeypatch.setitem(app.config, "JASPEN_AI_ROUTER_MODE", "active")
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setitem(app.config, "LLM_PROVIDER_MODELS", {
        **(app.config.get("LLM_PROVIDER_MODELS") or {}), "claude_haiku": HAIKU, "claude_sonnet": SONNET})
    client = TextClient()
    monkeypatch.setattr(anthropic_provider, "create_client", lambda *_a, **_k: client)
    return client


def _run(app, db, modern, policy, monkeypatch):
    from app.ai_runtime import execute_customer_text_operation

    monkeypatch.setitem(app.config, "JASPEN_FREE_MODEL_POLICY", policy)
    user = db.session.get(User, modern["owner"].id)
    before, _held = _spendable(db.session, modern["account"])
    with app.test_request_context():
        _value, _usage, settlement = execute_customer_text_operation(
            user, messages=[{"role": "user", "content": PROMPT}], system_prompt="Summarize the decision.",
            operation_type="context_summarization", model_type="orbit", max_tokens=500,
            thread_id=modern["thread"], idempotency_key=f"fmp-{policy}")
    _wait_idle(db.session)
    after, held = _spendable(db.session, modern["account"])
    operation = (db.session.query(AIBillingOperation).filter_by(organization_id=modern["org"].id)
                 .order_by(AIBillingOperation.authorized_at.desc()).first())
    calls = db.session.query(AIProviderCallUsage).filter_by(operation_id=operation.operation_id).all()
    return settlement, before - after, held, operation, calls


@pytest.mark.parametrize("policy,model", [("current", SONNET), ("haiku", HAIKU), ("haiku_sonnet_scoring", HAIKU)])
def test_a_free_operation_is_called_held_and_charged_at_the_policy_model(app, db, modern, priced, monkeypatch,
                                                                          policy, model):
    settlement, spent, held, operation, calls = _run(app, db, modern, policy, monkeypatch)
    assert priced.sent == [model]
    assert [c.model for c in calls] == [model]
    assert settlement["charged_credits"] == spent == CHARGE[model] and held == 0
    assert (operation.state, operation.delivery_status) == ("finalized", "delivered")


def test_the_haiku_hold_is_priced_below_the_sonnet_hold(app, db, modern, priced, monkeypatch):
    """The hold is priced at the model the call routes to: same bounds, half the rates, a smaller hold."""
    _s, _spent, _held, sonnet_op, _c = _run(app, db, modern, "current", monkeypatch)
    _s, _spent, _held, haiku_op, _c = _run(app, db, modern, "haiku", monkeypatch)
    assert haiku_op.initial_hold_credits < sonnet_op.initial_hold_credits
