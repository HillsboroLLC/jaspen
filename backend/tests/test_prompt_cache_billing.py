"""Prompt caching and the operation credit budget (Dec 3 2026 Free-plan efficiency work).

* Cached input is recorded apart from uncached input and priced at the bound version's own cache rates; a
  version without cache rates never prices (or permits) cached input.
* The provider adapter asks for caching only when the billing observer says the call's cached input can be
  priced and the operator switch is on: legacy turns (no observer) never cache.
* An operation never starts another provider call once its recorded cost reaches what the account can pay.

Every rate, conversion and credit amount is a test fixture.
"""

import copy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
import uuid

import pytest
import sqlalchemy as sa

import app.billing_ai_operations as ai
from app import billing_runtime_policies as bp
from app.ai_providers import anthropic as anthropic_provider
from app.ai_providers import observer as provider_observer
from app.billing_ai_operations import (
    OperationCreditLimitError,
    UnpricedModelError,
    check_provider_call,
    record_provider_call,
    settle_delivered_operation,
)
from app.models import PricingPolicyVersion, ProviderRateEntry
from app.models_billing_phase12 import AIProviderCallUsage
from tests.test_billing_ai_operations import (
    CLAUDE, CREDITS_PER_USD, RATES, account, authorize, call, capacity, db_now, pricing, refused, world,
)
from tests.test_billing_runtime_policies import RULES

CACHE = {"cache_write_5m_input": "3.75", "cache_read_input": "0.3"}  # fixture: 1.25x and 0.1x of CLAUDE's 3


def cached_pricing(session, *, cache=CACHE):
    """A pricing version whose CLAUDE entry carries cache rates (written before the version is effective)."""
    now = db_now(session)
    for old in session.execute(sa.select(PricingPolicyVersion).where(
            PricingPolicyVersion.state == "effective")).scalars():
        old.state, old.superseded_at = "superseded", now
    session.flush()
    version = PricingPolicyVersion(
        version=f"cache-test-{uuid.uuid4().hex[:10]}", state="draft", effective_at=now - timedelta(minutes=5),
        credit_conversion_version="cache-test", rounding_rule="ceil_whole_credit",
        conversion_json={"credits_per_provider_usd": CREDITS_PER_USD},
        customer_credit_impact=False, notice_required=False,
    )
    session.add(version)
    session.flush()
    for pair, (input_rate, output_rate) in RATES.items():
        session.add(ProviderRateEntry(
            pricing_policy_version_id=version.id, provider=pair[0], model=pair[1], currency="usd",
            unit_basis="per_1m_tokens", input_rate=input_rate, output_rate=output_rate,
            cache_tool_rate_json=cache if pair == CLAUDE else None,
            source_reference="fixture:cache", source_observed_at=now,
        ))
    session.flush()
    version.state, version.approved_at = "approved", now - timedelta(minutes=10)
    session.flush()
    version.state = "effective"
    session.flush()
    return version


def cached_world(session, *, credits=500):
    ns = account(session, credits=credits)
    ns.pricing = cached_pricing(session)
    ns.capacity = capacity(session, [ns.tier])
    return ns


def cached_call(session, op_id, index=0, *, tokens=(1000, 1000), write=None, read=None, now=None):
    now = now or db_now(session)
    return record_provider_call(
        session, operation_id=op_id, attempt_number=1, call_index=index, component="primary",
        provider=CLAUDE[0], model=CLAUDE[1], outcome="succeeded", usage_label="reported",
        input_tokens=tokens[0], output_tokens=tokens[1], requested_at=now - timedelta(seconds=2), finished_at=now,
        provider_request_id=f"req-{index}", cache_write_input_tokens=write, cache_read_input_tokens=read,
    )


def _check(session, op_id, index, model=CLAUDE):
    return check_provider_call(session, operation_id=op_id, attempt_number=1, call_index=index,
                               provider=model[0], model=model[1], max_input_tokens=100, max_output_tokens=100)


# ---------------------------------------------------------------------------
# The ledger: cached input recorded and priced exactly
# ---------------------------------------------------------------------------

def test_cached_input_is_recorded_apart_and_priced_at_the_versions_cache_rates(db):
    session = db.session
    ns = cached_world(session)
    op_id = authorize(session, ns).operation_id
    assert _check(session, op_id, 0)["cache_pricing"] is True

    usage, state = cached_call(session, op_id, write=10000, read=20000)

    assert state == "inserted"
    assert (usage.input_tokens, usage.cache_write_input_tokens, usage.cache_read_input_tokens) == (1000, 10000, 20000)
    # 1000*3 + 1000*15 + 10000*3.75 + 20000*0.3 = 61500 per 1M -> $0.0615 -> 61.5 credits -> 62 (ceil)
    assert usage.computed_cost_usd == Decimal("0.0615")
    done = settle_delivered_operation(session, operation_id=op_id, delivered_attempt_number=1)
    assert done.charged_credits == 62


def test_an_uncached_call_records_no_cache_columns_and_keeps_its_fingerprint(db):
    session = db.session
    ns = cached_world(session)
    op_id = authorize(session, ns).operation_id
    at = db_now(session)
    usage, _ = cached_call(session, op_id, now=at)
    assert (usage.cache_write_input_tokens, usage.cache_read_input_tokens) == (None, None)
    # Zero cache counts are the same facts as none: the replay is a duplicate, not a conflict.
    again, state = cached_call(session, op_id, write=0, read=0, now=at)
    assert state == "duplicate" and again.id == usage.id


def test_a_version_without_cache_rates_never_prices_cached_input(db):
    session = db.session
    ns = world(session)  # the ordinary fixture version: no cache rates
    op_id = authorize(session, ns).operation_id
    assert _check(session, op_id, 0)["cache_pricing"] is False
    refused(session, UnpricedModelError, "no cache rate", cached_call, session, op_id, write=500)


def test_unknown_usage_carries_no_cache_counts(db):
    session = db.session
    ns = cached_world(session)
    op_id = authorize(session, ns).operation_id
    now = db_now(session)
    refused(session, ai.AIBillingError, "no token counts", record_provider_call, session, operation_id=op_id,
            attempt_number=1, call_index=0, component="primary", provider=CLAUDE[0], model=CLAUDE[1],
            outcome="failed", usage_label="unknown", requested_at=now, error_category="timeout",
            cache_read_input_tokens=5)


def test_partial_cache_rates_are_no_cache_rates(db):
    session = db.session
    ns = account(session)
    ns.pricing = cached_pricing(session, cache={"cache_read_input": "0.3"})
    ns.capacity = capacity(session, [ns.tier])
    op_id = authorize(session, ns).operation_id
    assert _check(session, op_id, 0)["cache_pricing"] is False


# ---------------------------------------------------------------------------
# The operation budget
# ---------------------------------------------------------------------------

def test_no_further_call_starts_once_recorded_cost_reaches_what_the_account_can_pay(db):
    session = db.session
    ns = world(session, credits=60)
    op_id = authorize(session, ns).operation_id  # holds 36 of 60; 24 stay spendable
    _check(session, op_id, 0)  # the first call always starts
    call(session, op_id, 1, 0, tokens=(1000, 1000))  # 18 credits
    _check(session, op_id, 1)  # 18 < 60
    call(session, op_id, 1, 1, tokens=(10000, 2000), component="tool_iteration")  # +60 = 78
    refused(session, OperationCreditLimitError, "what the account can pay", _check, session, op_id, 2)


def test_a_budget_stop_states_what_the_turn_needed_and_what_the_account_could_pay(db):
    """The customer's out-of-credits answer quotes both amounts (ledger units), never provider costs."""
    session = db.session
    ns = world(session, credits=60)
    op_id = authorize(session, ns).operation_id
    call(session, op_id, 1, 0, tokens=(1000, 1000))  # 18
    call(session, op_id, 1, 1, tokens=(10000, 2000), component="tool_iteration")  # +60 = 78
    with pytest.raises(OperationCreditLimitError) as stop:
        _check(session, op_id, 2)
    assert (stop.value.required_credits, stop.value.available_credits) == (78, 60)


def test_the_budget_counts_the_members_other_spendable_credits(db):
    session = db.session
    ns = world(session, credits=500)
    op_id = authorize(session, ns).operation_id
    call(session, op_id, 1, 0, tokens=(10000, 2000))  # 60 credits: above the 36 hold, far below 500
    assert _check(session, op_id, 1)["remaining_operation_tokens"] > 0


# ---------------------------------------------------------------------------
# The staging pricing installer
# ---------------------------------------------------------------------------

def test_the_installer_writes_explicit_cache_rates_from_the_providers_multipliers(db):
    session = db.session
    rules = copy.deepcopy(RULES)
    rules["pricing"]["cache"] = {"provider": "anthropic", "write_5m_multiplier": "1.25", "read_multiplier": "0.1"}
    plain = f"{bp.TEST_LABEL}-pricing-{bp._fingerprint(bp._pricing_spec(RULES))[:16]}"

    result = bp.install_test_policies(session, rules=rules, approval_reference="ref")

    name, state = result["pricing"]
    assert state == "installed" and name != plain  # a new, separately approved version
    [rate] = session.query(ProviderRateEntry).join(PricingPolicyVersion).filter(
        PricingPolicyVersion.version == name).all()
    assert ai.cache_rates(rate) == (Decimal("3.75"), Decimal("0.3"))
    session.rollback()


def test_rules_without_cache_keep_their_version_name(db):
    spec = bp._pricing_spec(RULES)
    assert "cache_rates" not in spec


@pytest.mark.parametrize("cache,match", [
    ({"write_5m_multiplier": "1.25", "read_multiplier": "0.1"}, "names its provider"),
    ({"provider": "openai", "write_5m_multiplier": "1.25", "read_multiplier": "0.1"}, "no rates"),
    ({"provider": "anthropic", "write_5m_multiplier": "-1", "read_multiplier": "0.1"}, "non-negative"),
])
def test_invalid_cache_rules_are_refused(cache, match):
    rules = copy.deepcopy(RULES)
    rules["pricing"]["cache"] = cache
    with pytest.raises(bp.PolicyInstallError, match=match):
        bp._pricing_spec(rules)


# ---------------------------------------------------------------------------
# The provider adapter
# ---------------------------------------------------------------------------

SYSTEM = "<system_instructions>\nFixed rules.\n</system_instructions>\n[THREAD] this conversation"


class _Client:
    def __init__(self, usage):
        self.requests = []
        self.messages = self
        self._usage = usage

    def with_options(self, **_kwargs):
        return self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(id="msg_1", content=[], usage=self._usage)


class _Observer:
    def __init__(self, cache_pricing):
        self.cache_pricing = cache_pricing
        self.reports = []

    def before_call(self, provider, model, request):
        return {"cache_pricing": self.cache_pricing}

    def after_call(self, handle, outcome, *, input_tokens, output_tokens, error=None, status_code=None,
                   request_id=None, **cached):
        self.reports.append({"input": input_tokens, "output": output_tokens, **cached})


TOOLS = [{"name": "generate_scorecard", "description": "Score an option.", "input_schema": {"type": "object"}}]


def _send(app, *, enabled=True, observer=None, usage=None, tools=TOOLS):
    usage = usage or SimpleNamespace(input_tokens=40, output_tokens=7, cache_creation_input_tokens=900,
                                     cache_read_input_tokens=3000)
    client = _Client(usage)
    app.config["AI_PROMPT_CACHING_ENABLED"] = enabled
    try:
        with app.app_context():
            kwargs = dict(system=SYSTEM, messages=[{"role": "user", "content": "Should we bid?"}], max_tokens=50)
            if tools:
                kwargs["tools"] = tools
            if observer is None:
                anthropic_provider.message_create(client, candidates=["claude-test"], **kwargs)
            else:
                with provider_observer.observing(observer):
                    anthropic_provider.message_create(client, candidates=["claude-test"], **kwargs)
    finally:
        app.config.pop("AI_PROMPT_CACHING_ENABLED", None)
    return client.requests[-1]


def test_a_priced_observed_call_is_cached_with_the_same_text(app):
    observer = _Observer(cache_pricing=True)
    request = _send(app, observer=observer)

    fixed, thread = request["system"]
    assert fixed["cache_control"] == {"type": "ephemeral"} and "cache_control" not in thread
    assert fixed["text"] + thread["text"] == SYSTEM  # the model reads exactly the same instructions
    assert fixed["text"].endswith("</system_instructions>\n")
    [last] = request["messages"][-1]["content"]
    assert last == {"type": "text", "text": "Should we bid?", "cache_control": {"type": "ephemeral"}}
    # Cached input is reported apart from the uncached remainder.
    assert observer.reports == [{"input": 40, "output": 7, "cache_write_tokens": 900, "cache_read_tokens": 3000}]


@pytest.mark.parametrize("enabled,observer", [
    (False, _Observer(cache_pricing=True)),   # the operator switch is off
    (True, _Observer(cache_pricing=False)),   # the bound version cannot price cached input
    (True, None),                             # a legacy turn: no billing observer at all
], ids=["switch-off", "unpriced", "legacy"])
def test_no_caching_without_the_switch_a_priced_version_and_a_billing_observer(app, enabled, observer):
    request = _send(app, enabled=enabled, observer=observer)
    assert request["system"] == SYSTEM
    assert request["messages"] == [{"role": "user", "content": "Should we bid?"}]


def test_a_one_time_prompt_without_tools_is_not_cached(app):
    """A scorecard generation (no tools) is sent once: a cache write would only add the write premium."""
    request = _send(app, observer=_Observer(cache_pricing=True), tools=None)
    assert request["system"] == SYSTEM
    assert request["messages"] == [{"role": "user", "content": "Should we bid?"}]


def test_usage_counts_keep_measuring_the_whole_prompt():
    response = SimpleNamespace(usage=SimpleNamespace(input_tokens=40, output_tokens=7,
                                                     cache_creation_input_tokens=900, cache_read_input_tokens=3000))
    assert anthropic_provider.usage_counts(response) == (3940, 7)
    assert anthropic_provider.usage_breakdown(response) == (40, 7, 900, 3000)
    plain = SimpleNamespace(usage=SimpleNamespace(input_tokens=40, output_tokens=7))
    assert anthropic_provider.usage_counts(plain) == (40, 7)


def test_the_tail_breakpoint_marks_a_tool_result_round():
    request = anthropic_provider.with_prompt_cache({
        "system": "no marker here",
        "messages": [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        ]}],
    })
    assert request["system"] == [{"type": "text", "text": "no marker here", "cache_control": {"type": "ephemeral"}}]
    assert request["messages"][0]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    marks = sum("cache_control" in block for block in request["system"]) + sum(
        "cache_control" in block for block in request["messages"][-1]["content"])
    assert marks == 2  # well under the provider's four


def test_the_recorder_reports_cache_pricing_and_cached_usage():
    from app.billing_runtime_ai import Phase12CallRecorder

    recorded = []

    class Ctx:
        def begin_attempt(self):
            return 1

        def check_call(self, **_kwargs):
            return {"cache_pricing": True}

        def record_call(self, **facts):
            recorded.append(facts)

        def now(self):
            return "t"

    recorder = Phase12CallRecorder(Ctx())
    handle = recorder.before_call("anthropic", "claude-test", {"input_characters": 10, "max_output_tokens": 5})
    assert handle["cache_pricing"] is True
    recorder.after_call(handle, "succeeded", input_tokens=4, output_tokens=2, cache_write_tokens=9,
                        cache_read_tokens=0)
    assert (recorded[0]["cache_write_input_tokens"], recorded[0]["cache_read_input_tokens"]) == (9, 0)
    recorder.after_call({**handle, "call_index": 1}, "succeeded", input_tokens=4, output_tokens=2)
    assert "cache_write_input_tokens" not in recorded[1]


# ---------------------------------------------------------------------------
# Migration a9c1e3b5d7f2: SQLite round trip; PostgreSQL settlement guard prices cached input
# ---------------------------------------------------------------------------

def _cache_revision():
    from alembic.script import ScriptDirectory
    from tests.test_billing_ai_operations import MIGRATIONS_DIR
    return ScriptDirectory(MIGRATIONS_DIR).get_revision("a9c1e3b5d7f2").module


def test_sqlite_cache_migration_round_trip_keeps_the_immutability_triggers(tmp_path):
    from app import db as flask_db
    from tests.test_billing_ai_operations import PHASE12_TABLES, _ops, _revision

    module = _cache_revision()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'cache.sqlite'}")
    triggers = lambda: set(engine.connect().execute(sa.text(  # noqa: E731
        "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='ai_provider_call_usage'")).scalars())
    columns = lambda: {c["name"] for c in sa.inspect(engine).get_columns("ai_provider_call_usage")}  # noqa: E731
    try:
        flask_db.metadata.create_all(engine, tables=[
            t for t in flask_db.metadata.sorted_tables if t.name not in PHASE12_TABLES])
        with _ops(engine):
            _revision().upgrade()
        before = triggers()
        assert {"trg_phase12_usage_update", "trg_phase12_usage_delete"} <= before
        with _ops(engine):
            module.upgrade()
        assert {"cache_write_input_tokens", "cache_read_input_tokens"} <= columns()
        assert triggers() == before
        with _ops(engine):
            module.downgrade()
        assert not {"cache_write_input_tokens", "cache_read_input_tokens"} & columns()
        assert triggers() == before
    finally:
        engine.dispose()


def test_sqlite_cache_migration_downgrade_refuses_while_cached_usage_is_recorded(tmp_path):
    from tests.test_billing_ai_operations import _ops

    module = _cache_revision()
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'refuse.sqlite'}")
    try:
        with engine.begin() as connection:
            connection.execute(sa.text(
                "CREATE TABLE ai_provider_call_usage (id INTEGER PRIMARY KEY, usage_label VARCHAR(16))"))
        with _ops(engine):
            module.upgrade()
        with engine.begin() as connection:
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(sa.text("INSERT INTO ai_provider_call_usage (usage_label, cache_read_input_tokens) "
                                           "VALUES ('unknown', 5)"))
        with engine.begin() as connection:
            connection.execute(sa.text("INSERT INTO ai_provider_call_usage (usage_label, cache_read_input_tokens) "
                                       "VALUES ('reported', 5)"))
        with pytest.raises(module.CachedUsageRecordedError):
            with _ops(engine):
                module.downgrade()
    finally:
        engine.dispose()


@pytest.mark.skipif(not __import__("os").environ.get("TEST_DATABASE_URL"),
                    reason="local disposable PostgreSQL is not configured")
def test_postgres_guard_settles_a_cached_call_at_its_priced_usage_and_no_more():
    from tests.test_billing_ai_operations import _migrated_engine, migrated_session

    engine = _migrated_engine()
    try:
        with migrated_session(engine) as session:
            ns = cached_world(session)
            session.commit()
            op_id = authorize(session, ns).operation_id
            session.commit()
            cached_call(session, op_id, write=10000, read=20000)
            session.commit()
            done = settle_delivered_operation(session, operation_id=op_id, delivered_attempt_number=1)
            session.commit()
            assert done.charged_credits == 62  # the guard priced the cached input; uncached alone is 18
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Bounded exposure: the next call's estimated cost (Dec 4 2026)
# ---------------------------------------------------------------------------
# Fixture: CLAUDE $3/$15 per 1M, 1000 credits per USD; the first hold is 36 credits (2000/2000 tokens).

def _next(session, op_id, index, *, expected=None, repeated=None, max_input=8000, max_output=4000):
    return check_provider_call(session, operation_id=op_id, attempt_number=1, call_index=index,
                               provider=CLAUDE[0], model=CLAUDE[1], max_input_tokens=max_input,
                               max_output_tokens=max_output, expected_input_tokens=expected,
                               repeated_input_tokens=repeated)


def _spent_36(session, credits=40):
    ns = cached_world(session, credits=credits)  # pays 36 held + 4 available = 40
    op_id = authorize(session, ns).operation_id
    cached_call(session, op_id, tokens=(2000, 2000))  # 6 + 30 = 36 credits recorded
    return op_id


def test_a_later_call_starts_when_its_estimate_fits_within_one_ordinary_call_of_exposure(db):
    session = db.session
    op_id = _spent_36(session)
    # 2000 input (6) + the largest output so far, 2000 (30): 36 + 36 = 72 <= 40 + 36.
    assert _next(session, op_id, 1, expected=2000)["cache_pricing"] is True


def test_a_later_call_whose_estimate_exceeds_the_exposure_does_not_start(db):
    session = db.session
    op_id = _spent_36(session)
    # 8000 input (24) + 2000 output (30): 36 + 54 = 90 > 40 + 36.
    with pytest.raises(OperationCreditLimitError, match="estimated cost"):
        _next(session, op_id, 1, expected=8000)
    # Without the runtime's estimate the input bound is used: the same refusal.
    with pytest.raises(OperationCreditLimitError):
        _next(session, op_id, 1)


def test_an_estimate_stop_states_the_recorded_cost_plus_the_next_call(db):
    session = db.session
    op_id = _spent_36(session)
    with pytest.raises(OperationCreditLimitError, match="estimated cost") as stop:
        _next(session, op_id, 1, expected=8000)
    assert (stop.value.required_credits, stop.value.available_credits) == (36 + 54, 40)


def test_the_repeated_prompt_is_estimated_at_the_cache_read_rate_when_the_operation_caches(db):
    session = db.session
    ns = cached_world(session, credits=40)
    op_id = authorize(session, ns).operation_id
    cached_call(session, op_id, tokens=(2, 2000), write=1998)  # ~7.5 + 30 = ~38 credits
    # 8000 input, 7000 repeated: 1000 * 3.75 + 7000 * 0.3 = 5.85 + 30 output = ~36; 38 + 36 <= 76.
    _next(session, op_id, 1, expected=8000, repeated=7000)
    # Priced uncached, the same call would not start (38 + 54 > 76).
    with pytest.raises(OperationCreditLimitError):
        _next(session, op_id, 1, expected=8000, repeated=0)


def test_the_first_call_of_an_operation_is_never_blocked_by_the_estimate(db):
    session = db.session
    ns = cached_world(session, credits=40)
    op_id = authorize(session, ns).operation_id
    _next(session, op_id, 0, expected=8000)


def test_the_recorder_estimates_from_the_previous_calls_exact_input(app):
    from app.billing_runtime_ai import CHARS_PER_TOKEN_BOUND, Phase12CallRecorder

    class Ctx:
        def __init__(self):
            self.checks = []

        def begin_attempt(self):
            return 1

        def check_call(self, **kwargs):
            self.checks.append(kwargs)
            return {"cache_pricing": True}

        def record_call(self, **_kwargs):
            pass

        def now(self):
            return None

    ctx = Ctx()
    recorder = Phase12CallRecorder(ctx)
    handle = recorder.before_call("anthropic", "m", {"input_characters": 40000, "max_output_tokens": 500})
    assert "expected_input_tokens" not in ctx.checks[-1]
    recorder.after_call(handle, "succeeded", input_tokens=2, output_tokens=300, cache_write_tokens=9998)
    recorder.before_call("anthropic", "m", {"input_characters": 46000, "max_output_tokens": 500})
    assert ctx.checks[-1]["repeated_input_tokens"] == 10000
    assert ctx.checks[-1]["expected_input_tokens"] == 10000 + 6000 // CHARS_PER_TOKEN_BOUND
