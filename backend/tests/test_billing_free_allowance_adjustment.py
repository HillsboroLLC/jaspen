"""An approved Free allowance adjustment for an existing Free account, within its current period.

The account keeps its period, its funded lot, its usage and its renewal date; it gains the difference for
the rest of the period and is funded at the new allowance from its next period. Other accounts keep their
own allowance. Runs on SQLite and, with TEST_DATABASE_URL, on PostgreSQL (create_all); the migrated
PostgreSQL test below runs every live database guard.
"""

from datetime import timedelta
import threading
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app import billing_cutover as bc
from app import billing_runtime_funding as funding
from app import billing_runtime_readers as readers
from app.billing_ai_operations import settle_delivered_operation
from app.models import (
    CreditLedgerEntry,
    CreditLot,
    CreditPeriod,
    DomainEvent,
    EntitlementInstance,
    IdempotencyRegistry,
)
from app.models_billing_free_allowance import FreeAllowanceAdjustment
from tests.test_billing_ai_operations import authorize, call, capacity, pricing
from tests.test_billing_runtime_funding import _catalog, _cli, _modern_org

ALL = ",".join(bc.FAMILIES)
FREE_300, FREE_500 = 300_000, 500_000


@pytest.fixture
def families(monkeypatch):
    monkeypatch.setenv(bc.SETTING, ALL)


def _context(session, org):
    return bc.modern_context(session, family="credit_funding", organization_id=org.id)


def _meter(session, org, at=None):
    context = bc.modern_context(session, family="readers", organization_id=org.id)
    return readers.modern_usage_meter_state(session, context=context, at=at)


def _free_org(session, app):
    owner, org, assignment = _modern_org(session)
    return owner, org, assignment.billing_account_id


def _spend(session, owner, org, account_id):
    """Settle one delivered AI operation through the Phase 12 path; returns what it charged."""
    ns = SimpleNamespace(owner=owner.id, org=org.id, account=account_id)
    authorized = authorize(session, ns)
    call(session, authorized.operation_id, tokens=(1000, 1000))
    settle_delivered_operation(session, operation_id=authorized.operation_id, delivered_attempt_number=1)
    session.commit()
    return -int(session.execute(sa.select(sa.func.sum(CreditLedgerEntry.held_delta)).where(
        CreditLedgerEntry.operation_id == authorized.operation_id,
        CreditLedgerEntry.entry_type == "settlement")).scalar_one())


def _ledger(session, account_id):
    return sorted((e.id, e.lot_id, e.entry_type, e.available_delta, e.held_delta) for e in session.execute(
        sa.select(CreditLedgerEntry).where(CreditLedgerEntry.billing_account_id == account_id)).scalars())


def _lots(session, account_id):
    return {lot.id: (lot.source_type, lot.original_amount) for lot in session.execute(
        sa.select(CreditLot).where(CreditLot.billing_account_id == account_id)).scalars()}


def _setup(session, app, *, spend=True):
    """A Free account on v1 (300) with some usage, then a recorded v2 (500) that has not reached it."""
    owner, org, account_id = _free_org(session, app)
    _catalog(session, app, owner)
    assert funding.allocate_free(session, _context(session, org)).credit_amount == FREE_300
    session.commit()
    used = 0
    if spend:
        pricing(session)
        capacity(session, ["plan.free"])
        session.commit()
        used = _spend(session, owner, org, account_id)
        assert used > 0
    assert funding.define_free_allowance(session, approver_user_id=owner.id, credits=500,
                                         approval_reference="decision-free-500") == (2, "inserted")
    session.commit()
    return owner, org, account_id, used


def _adjust(session, org, owner, reference="decision-free-500-existing"):
    result = funding.adjust_free_allowance(session, _context(session, org), approver_user_id=owner.id,
                                           approval_reference=reference)
    session.commit()
    return result


# ---------------------------------------------------------------------------
# The adjustment, the meter, and the next period
# ---------------------------------------------------------------------------

def test_the_adjustment_reconciles_the_current_period_and_renews_at_the_new_allowance(db, app, families,
                                                                                      monkeypatch):
    session = db.session
    owner, org, account_id, used = _setup(session, app)
    before = _meter(session, org)
    assert (before["monthly_limit"], before["cycle_limit"], before["used"]) == (FREE_300, FREE_300, used)
    assert before["monthly_remaining"] == FREE_300 - used
    ledger_before, lots_before = _ledger(session, account_id), _lots(session, account_id)
    prior = funding.active_free_instance(session, account_id)

    result = _adjust(session, org, owner)
    assert (result.outcome, result.prior_period_amount, result.credit_amount, result.difference_amount) == (
        "inserted", FREE_300, FREE_500, FREE_500 - FREE_300)

    after = _meter(session, org)
    # Monthly allowance 500, consumed unchanged, available = the rest of 500; same period and renewal.
    assert (after["monthly_limit"], after["cycle_limit"], after["used"]) == (FREE_500, FREE_500, used)
    assert after["monthly_remaining"] == after["remaining"] == FREE_500 - used
    assert after["cycle_limit"] == after["used"] + after["monthly_remaining"]
    assert (after["reset_at"], after["renews_at"], after["next_allocation_at"]) == (
        before["reset_at"], before["renews_at"], before["next_allocation_at"])

    # Append-only: every earlier entry and lot is unchanged; one difference lot and one grant are added.
    ledger_after, lots_after = _ledger(session, account_id), _lots(session, account_id)
    assert set(ledger_before) <= set(ledger_after) and len(ledger_after) == len(ledger_before) + 1
    assert {k: v for k, v in lots_after.items() if k in lots_before} == lots_before
    adjustment = session.get(FreeAllowanceAdjustment, result.adjustment_id)
    lot = session.get(CreditLot, adjustment.funded_lot_id)
    period = session.get(CreditPeriod, adjustment.credit_period_id)
    assert (lot.source_type, lot.source_id, lot.original_amount) == ("free_recurring", adjustment.id, 200_000)
    assert funding._utc(lot.expires_at) == funding._utc(period.ends_at)
    grant = session.get(CreditLedgerEntry, adjustment.grant_entry_id)
    assert (grant.entry_type, grant.available_delta, grant.reason_code, grant.actor_id) == (
        "grant", 200_000, "free_allowance_adjustment", owner.id)

    # The prior Free entitlement expired; its successor is on v2, supersedes it, and carries the approval.
    session.refresh(prior)
    successor = funding.active_free_instance(session, account_id)
    assert prior.state == "expired" and successor.supersedes_instance_id == prior.id
    assert successor.approval_evidence_reference == "decision-free-500-existing"
    assert adjustment.approved_by_user_id == owner.id
    event = session.get(DomainEvent, adjustment.domain_event_id)
    assert (event.event_type, event.aggregate_id) == ("free_allowance_adjusted", adjustment.id)

    # Allocation for this period never funds again.
    again = funding.allocate_free(session, _context(session, org))
    session.commit()
    assert (again.outcome, again.credit_amount) == ("duplicate", FREE_500)
    assert _ledger(session, account_id) == ledger_after

    # Next period: 500, from the unchanged anchor; the meter reads the new period.
    later = funding._utc(period.ends_at) + timedelta(hours=1)
    monkeypatch.setattr(funding, "_database_now", lambda _s: later)
    renewed = funding.allocate_free(session, _context(session, org))
    session.commit()
    assert (renewed.outcome, renewed.period_index, renewed.credit_amount) == ("inserted", 1, FREE_500)
    replay = funding.allocate_free(session, _context(session, org))
    assert replay.outcome == "duplicate"
    monkeypatch.undo()
    monkeypatch.setenv(bc.SETTING, ALL)
    next_meter = _meter(session, org, at=later)
    assert (next_meter["monthly_limit"], next_meter["cycle_limit"], next_meter["used"]) == (FREE_500, FREE_500, 0)
    assert next_meter["reset_at"] == before["renews_at"]


def test_an_account_with_no_usage_and_an_unopened_period_is_opened_then_adjusted(db, app, families):
    session = db.session
    owner, org, account_id = _free_org(session, app)
    _catalog(session, app, owner)
    funding.allocate_free(session, _context(session, org))
    session.commit()
    funding.define_free_allowance(session, approver_user_id=owner.id, credits=500, approval_reference="r")
    session.commit()
    result = _adjust(session, org, owner)
    assert (result.outcome, result.difference_amount) == ("inserted", 200_000)
    meter = _meter(session, org)
    assert (meter["monthly_limit"], meter["cycle_limit"], meter["used"], meter["monthly_remaining"]) == (
        FREE_500, FREE_500, 0, FREE_500)


# ---------------------------------------------------------------------------
# Retries, replays and concurrency
# ---------------------------------------------------------------------------

def test_duplicate_requests_fund_once_and_return_the_recorded_result(db, app, families, capsys):
    session = db.session
    owner, org, account_id, _used = _setup(session, app, spend=False)
    first = _adjust(session, org, owner)
    ledger = _ledger(session, account_id)
    second = _adjust(session, org, owner)
    assert (second.outcome, second.adjustment_id, second.difference_amount) == (
        "duplicate", first.adjustment_id, first.difference_amount)
    # A different reference is still the same adjustment (one per account and Free version).
    third = _adjust(session, org, owner, reference="another-reference")
    assert (third.outcome, third.adjustment_id) == ("duplicate", first.adjustment_id)
    code, out = _cli(app, ["adjust-free-allowance", "--organization-id", org.id, "--approver-user-id", owner.id,
                           "--approval-reference", "decision-free-500-existing", "--confirm-write"], capsys)
    assert code == 0 and out["adjustment"]["outcome"] == "duplicate"
    assert _ledger(session, account_id) == ledger
    assert session.query(FreeAllowanceAdjustment).filter_by(billing_account_id=account_id).count() == 1
    assert session.query(EntitlementInstance).filter_by(billing_account_id=account_id).count() == 2
    assert session.query(IdempotencyRegistry).filter_by(
        namespace=funding.ADJUSTMENT_NAMESPACE).filter(
        IdempotencyRegistry.key.like(f"%{account_id}%")).count() == 1


def test_an_account_already_on_the_version_in_force_is_unchanged(db, app, families):
    session = db.session
    approver, _first_org, _first_account = _free_org(session, app)
    _catalog(session, app, approver)
    funding.define_free_allowance(session, approver_user_id=approver.id, credits=500, approval_reference="r")
    session.commit()
    owner, org, account_id = _free_org(session, app)  # opened after v2 took effect
    funding.allocate_free(session, _context(session, org))
    session.commit()
    ledger = _ledger(session, account_id)
    result = _adjust(session, org, owner)
    assert (result.outcome, result.credit_amount) == ("already_current", FREE_500)
    assert _ledger(session, account_id) == ledger


@pytest.mark.postgres
def test_postgres_concurrent_requests_fund_once(db, app, families):
    """Two sessions race the same adjustment: the account lock and the claim let exactly one fund."""
    if db.engine.dialect.name != "postgresql":
        pytest.skip("PostgreSQL row locks only")
    session = db.session
    owner, org, account_id, _used = _setup(session, app, spend=False)
    owner_id, org_id = owner.id, org.id
    session.commit()
    outcomes, errors, barrier = [], [], threading.Barrier(2)

    def worker():
        with app.app_context():
            session = db.session
            try:
                barrier.wait(timeout=10)
                context = bc.modern_context(session, family="credit_funding", organization_id=org_id)
                result = funding.adjust_free_allowance(session, context, approver_user_id=owner_id,
                                                       approval_reference="decision-free-500-existing")
                session.commit()
                outcomes.append(result.outcome)
            except Exception as exc:  # noqa: BLE001 - reported below
                session.rollback()
                errors.append(repr(exc))
            finally:
                db.session.remove()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not errors and sorted(outcomes) == ["duplicate", "inserted"]
    session.expire_all()
    assert session.query(FreeAllowanceAdjustment).filter_by(billing_account_id=account_id).count() == 1
    assert session.query(CreditLot).filter_by(billing_account_id=account_id).count() == 2


# ---------------------------------------------------------------------------
# Isolation, refusals, and paid plans
# ---------------------------------------------------------------------------

def test_only_the_selected_account_changes(db, app, families, monkeypatch):
    session = db.session
    owner, org, account_id, _used = _setup(session, app, spend=False)
    _other_owner, other, other_account = _free_org(session, app)
    # The other account opened before v2 took effect is on v1; open it under v1 explicitly.
    other_context = _context(session, other)
    v1_now = funding.current_definition
    monkeypatch.setattr(funding, "current_definition",
                        lambda s, k, at: session.query(funding.EntitlementDefinition).filter_by(key=k, version=1).one())
    funding.allocate_free(session, other_context)
    session.commit()
    monkeypatch.setattr(funding, "current_definition", v1_now)
    other_ledger, other_meter = _ledger(session, other_account), _meter(session, other)
    assert other_meter["monthly_limit"] == FREE_300

    _adjust(session, org, owner)
    assert _ledger(session, other_account) == other_ledger
    still = _meter(session, other)
    assert {k: v for k, v in still.items() if k != "as_of"} == {k: v for k, v in other_meter.items() if k != "as_of"}
    # The other account still renews at its own allowance.
    period = session.query(CreditPeriod).filter_by(billing_account_id=other_account).one()
    later = funding._utc(period.ends_at) + timedelta(hours=1)
    monkeypatch.setattr(funding, "_database_now", lambda _s: later)
    assert funding.allocate_free(session, other_context).credit_amount == FREE_300
    session.rollback()


def test_refusals(db, app, families, monkeypatch):
    session = db.session
    owner, org, account_id, _used = _setup(session, app, spend=False)
    context = _context(session, org)
    with pytest.raises(funding.FundingRuntimeError, match="approver"):
        funding.adjust_free_allowance(session, context, approver_user_id="nobody", approval_reference="r")
    with pytest.raises(funding.FundingRuntimeError, match="approval reference"):
        funding.adjust_free_allowance(session, context, approver_user_id=owner.id, approval_reference=" ")
    with pytest.raises(funding.FundingRuntimeError, match="modern billing"):
        funding.adjust_free_allowance(session, None, approver_user_id=owner.id, approval_reference="r")
    session.rollback()
    # A lower allowance is never applied within a period.
    funding.define_free_allowance(session, approver_user_id=owner.id, credits=200, approval_reference="lower")
    session.commit()
    with pytest.raises(funding.FundingRuntimeError, match="only a larger"):
        funding.adjust_free_allowance(session, context, approver_user_id=owner.id, approval_reference="r")
    session.rollback()
    assert session.query(FreeAllowanceAdjustment).filter_by(billing_account_id=account_id).count() == 0
    # Production runtimes and a disabled family refuse before any write.
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(funding.FundingRuntimeError, match="production"):
        funding.adjust_free_allowance(session, context, approver_user_id=owner.id, approval_reference="r")
    monkeypatch.delenv("APP_ENV")
    monkeypatch.setenv(bc.SETTING, "identity")
    with pytest.raises(bc.BillingCutoverError):
        funding.adjust_free_allowance(session, context, approver_user_id=owner.id, approval_reference="r")


def test_a_paid_account_is_refused_and_its_meter_is_unchanged(db, monkeypatch):
    from tests.test_billing_runtime_readers import context as readers_context, modern_org

    monkeypatch.setenv(bc.SETTING, ALL)
    session = db.session
    ns = modern_org(session, plan="team")
    session.commit()
    meter = readers.modern_usage_meter_state(session, context=readers_context(session, ns))
    owner = ns.owner if isinstance(ns.owner, str) else ns.owner.id
    context = bc.modern_context(session, family="credit_funding", organization_id=ns.org)
    with pytest.raises(funding.FundingRuntimeError):
        funding.adjust_free_allowance(session, context, approver_user_id=owner, approval_reference="r")
    session.rollback()
    again = readers.modern_usage_meter_state(session, context=readers_context(session, ns))
    assert {k: v for k, v in again.items() if k != "as_of"} == {k: v for k, v in meter.items() if k != "as_of"}


# ---------------------------------------------------------------------------
# PostgreSQL, fully migrated: every live guard, concurrency, forged evidence
# ---------------------------------------------------------------------------

@pytest.mark.postgres
def test_postgres_migrated_adjustment_passes_every_guard_and_refuses_forgery(db, app, families):
    from sqlalchemy.orm import Session
    from tests.test_billing_migration import _migrated_engine

    engine = _migrated_engine()
    try:
        # The migrated schema is shared across test files and runs: work from whatever Free version is in force.
        with Session(engine, expire_on_commit=False) as session:
            owner, org, assignment = _modern_org(session)
            account_id = assignment.billing_account_id
            # The shared schema's catalog must reach back as far as the journeys' payments (400 days).
            from tests.billing_i2_support import define_catalog

            define_catalog(session, app, owner)
            opened = funding.allocate_free(session, _context(session, org))
            assert opened.outcome == "inserted"
            session.commit()
            old_amount, new_amount = opened.credit_amount, opened.credit_amount + 100_000
            funding.define_free_allowance(session, approver_user_id=owner.id, credits=new_amount // 1000,
                                          approval_reference="decision-free-increase")
            session.commit()
            owner_id, org_id = owner.id, org.id

        outcomes, errors, barrier = [], [], threading.Barrier(2)

        def worker():
            with Session(engine, expire_on_commit=False) as session:
                try:
                    barrier.wait(timeout=10)
                    context = bc.modern_context(session, family="credit_funding", organization_id=org_id)
                    result = funding.adjust_free_allowance(session, context, approver_user_id=owner_id,
                                                           approval_reference="decision-free-500-existing")
                    session.commit()  # the deferred guards run here
                    outcomes.append(result)
                except Exception as exc:  # noqa: BLE001 - reported below
                    session.rollback()
                    errors.append(repr(exc))

        db.session.commit()  # release the fixture's snapshot before the workers lock the account
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        assert not errors
        assert sorted(r.outcome for r in outcomes) == ["duplicate", "inserted"]
        assert len({r.adjustment_id for r in outcomes}) == 1

        with Session(engine, expire_on_commit=False) as session:
            adjustment = session.execute(sa.select(FreeAllowanceAdjustment).where(
                FreeAllowanceAdjustment.billing_account_id == account_id)).scalar_one()
            assert (adjustment.prior_period_amount, adjustment.credit_amount) == (old_amount, 100_000)
            lots = session.execute(sa.select(CreditLot).where(CreditLot.billing_account_id == account_id)).scalars()
            assert sorted(lot.original_amount for lot in lots) == sorted([100_000, old_amount])
            from app.billing_projections import project_plan_terms

            terms = project_plan_terms(session, billing_account_id=account_id)
            assert (terms["monthly_credit_amount"], terms["period"]["allocated"]) == (new_amount, new_amount)
            assert funding.allocate_free(session, _context(session, SimpleNamespace(id=org_id))).outcome == "duplicate"
            session.commit()

            # Evidence is immutable.
            with pytest.raises(sa.exc.DBAPIError, match="immutable"):
                session.execute(sa.update(FreeAllowanceAdjustment).where(
                    FreeAllowanceAdjustment.id == adjustment.id).values(credit_amount=300_000))
            session.rollback()

            # A free_recurring lot that does not equal its adjustment evidence is refused.
            period = session.get(CreditPeriod, adjustment.credit_period_id)
            session.add(CreditLot(
                billing_account_id=account_id, source_type="free_recurring", source_id=adjustment.id,
                original_amount=999_000, available_at=adjustment.applied_at, expires_at=period.ends_at,
                origin_evidence_json={"forged": True}))
            with pytest.raises(sa.exc.DBAPIError, match="recurring lot requires"):
                session.flush()
            session.rollback()

            # Offer the earlier amount again (a newer version), so later tests on this schema see it.
            funding.define_free_allowance(session, approver_user_id=owner_id, credits=old_amount // 1000,
                                          approval_reference="test-restore-offered-free-allowance")
            session.commit()
    finally:
        engine.dispose()
