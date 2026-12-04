"""D18 row 17, I2: the modern credit-funding family runtime (``credit_funding``).

This is the only live module that reaches the inactive Phase 4/6/9 funding services for
modern organizations. Every entry point requires a ``ModernContext`` from
``billing_cutover.modern_context(family="credit_funding")``, or the switch itself for
operator commands, so nothing here runs while the family is off. Legacy accounts never
reach it.

**Definitions (D2, staging only).** ``define_test_catalog`` records approved entitlement
definitions copied from the configured catalog only: plan credits, ``included_seats`` and
credit-pack prices. Nothing is invented. Each definition is labeled test pricing and cites
``founder-decision-D2-2026-11-26``. The approver is an explicit argument. Keys follow the
coordinator-approved convention: ``plan.free``, ``plan.<plan>.monthly``,
``plan.<plan>.annual`` (exclusivity key ``plan``) and ``pack.<pack>``. Enterprise
contracts keep their own Phase 11 keys.

**Free allowance (D4).** Each modern organization owns its Free allowance: one
organization lot per calendar month from the billing account anchor, using the approved
``plan.free`` definition's quantity. There is no personal Free credit.

**Free allowance adjustment.** A later Free version never reaches an open Free entitlement by itself.
``adjust_free_allowance`` is the explicit, approved command that moves one existing Free account onto the
Free version in force: its Free entitlement is superseded by one on the new version, the current period
keeps its funded lot and gains one difference lot for the rest of the period (evidence row
``free_allowance_adjustments``), and later periods are funded at the new amount.

**Communications.** No customer template, channel or locale is approved, and wording
needs Lydia's approval before production. Phase 5.4 still requires an obligation, so a
staging-only placeholder (channel ``none``, version ``unapproved-v0``) is recorded. It is
refused in a production runtime, and no worker exists to deliver it.
"""

from dataclasses import dataclass
import hashlib
import json
import uuid

from sqlalchemy import select

from .billing_allocations import (
    RecurringAllocationError,
    RecurringAllocationRetryError,
    _claim_registry,
    _complete_registry_if_claimed,
    _record_event,
    allocate_recurring_credits,
)
from .billing_cutover import _database_now, cutover_config
from .billing_entitlements import append_entitlement_transition, monthly_period_bounds
from .billing_ledger import append_entry, lock_billing_account
from .models import (
    BillingAccount,
    CreditLedgerEntry,
    CreditLot,
    CreditPeriod,
    EntitlementDefinition,
    EntitlementInstance,
    IdempotencyRegistry,
)
from .models_billing_free_allowance import FreeAllowanceAdjustment
from .models_billing_identity import BillingModelAssignment


FAMILY = "credit_funding"
APPROVAL_EVIDENCE = "founder-decision-D2-2026-11-26"
FREE_APPROVAL_EVIDENCE = "founder-decision-D4-2026-11-26"
PRICING_LABEL = "test"
PLAN_EXCLUSIVITY_KEY = "plan"
PACK_EXCLUSIVITY_KEY = "credit_pack"
INTERVALS = ("monthly", "annual")
PERIOD_KINDS = {"monthly": "monthly_subscription", "annual": "annual_monthly"}
TRANSITION_NAMESPACE = "billing_runtime_entitlement_transition"
SYSTEM_ACTOR = ("system", "billing_runtime")
PLACEHOLDER_TEMPLATE_VERSION = "unapproved-v0"
PLACEHOLDER_CHANNEL = "none"
PLACEHOLDER_LOCALE = "en-US"


class FundingRuntimeError(Exception):
    """A funding command cannot proceed (operational message only)."""


class FundingRetryError(FundingRuntimeError):
    """A concurrent command holds the identity; retry the transaction."""


# ---------------------------------------------------------------------------
# Keys and placeholders
# ---------------------------------------------------------------------------

def plan_definition_key(plan_key, interval=None):
    """``plan.free`` or ``plan.<plan>.<monthly|annual>`` (coordinator-approved convention)."""
    plan_key = str(plan_key or "").strip().lower()
    if not plan_key:
        raise FundingRuntimeError("a plan key is required")
    if plan_key == "free":
        return "plan.free"
    if interval not in INTERVALS:
        raise FundingRuntimeError("a paid plan definition needs interval monthly or annual")
    return f"plan.{plan_key}.{interval}"


def plan_tier_key(definition_or_key):
    """The capacity tier (``plan.<plan>``) of a plan definition or definition key."""
    key = definition_or_key.key if isinstance(definition_or_key, EntitlementDefinition) else str(definition_or_key)
    parts = key.split(".")
    if len(parts) < 2 or parts[0] != "plan":
        raise FundingRuntimeError("not a plan definition key")
    return f"plan.{parts[1]}"


def pack_definition_key(pack_key):
    pack_key = str(pack_key or "").strip().lower()
    if not pack_key:
        raise FundingRuntimeError("a credit pack key is required")
    return f"pack.{pack_key}"


def _refuse_production():
    from .rate_limits import is_production_runtime

    if is_production_runtime():
        raise FundingRuntimeError(
            "staging-only billing placeholders are refused in a production runtime")


def placeholder_obligations(event_type):
    """The staging-only Phase 5.4 obligation (Q2/Q5): never sent, refused in production."""
    _refuse_production()
    return [{"template_key": str(event_type), "template_version": PLACEHOLDER_TEMPLATE_VERSION,
             "channel": PLACEHOLDER_CHANNEL, "locale": PLACEHOLDER_LOCALE}]


def _fingerprint(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def require_family(config=None):
    from .billing_cutover import _require_family

    _require_family(FAMILY, config)


# ---------------------------------------------------------------------------
# D2 test catalog
# ---------------------------------------------------------------------------

def _whole_credits(tokens, label):
    """A configured quantity in ledger units: the internal unit (Phase 14 Gate 1, ``jaspen.legacy_internal_unit.v1``;
    1,000 per displayed credit), the unit Phase 12 pricing converts provider cost into. It must be a whole number
    of displayed credits."""
    from .billing_config import TOKENS_PER_CREDIT

    if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens <= 0:
        raise FundingRuntimeError(f"{label}: the configured quantity is not a positive integer")
    if tokens % TOKENS_PER_CREDIT:
        raise FundingRuntimeError(f"{label}: the configured quantity is not a whole number of credits")
    return tokens


def _price_minor(amount, label):
    if amount is None or isinstance(amount, bool):
        raise FundingRuntimeError(f"{label}: no configured price")
    minor = round(float(amount) * 100)
    if minor <= 0 or abs(minor - float(amount) * 100) > 1e-6:
        raise FundingRuntimeError(f"{label}: the configured price is not a positive whole number of cents")
    return int(minor)


def test_catalog_specs(app_config, currency="usd"):
    """The definitions the configured catalog supports (values copied, never invented)."""
    from .billing_config import get_credit_packs, get_plan_catalog

    specs = []
    plans = get_plan_catalog(app_config)
    free = plans.get("free") or {}
    specs.append({
        "key": plan_definition_key("free"), "exclusivity_key": PLAN_EXCLUSIVITY_KEY,
        "capabilities": {"pricing_label": PRICING_LABEL, "plan_key": "free"},
        "funding": {"schema_version": 1, "period_kind": "free",
                    "credit_amount": _whole_credits(free.get("monthly_credits"), "free")},
    })
    for plan_key, plan in plans.items():
        if plan_key == "free" or plan.get("sales_only") or not plan.get("self_serve"):
            continue
        for interval in INTERVALS:
            capabilities = {"pricing_label": PRICING_LABEL, "plan_key": plan_key, "interval": interval}
            if plan.get("included_seats") is not None:
                capabilities["included_seats"] = int(plan["included_seats"])
            specs.append({
                "key": plan_definition_key(plan_key, interval), "exclusivity_key": PLAN_EXCLUSIVITY_KEY,
                "capabilities": capabilities,
                "funding": {"schema_version": 1, "period_kind": PERIOD_KINDS[interval],
                            "credit_amount": _whole_credits(plan.get("monthly_credits"), plan_key)},
            })
    from .billing_financial_effects import PURCHASE_EXPIRY

    for pack_key, pack in get_credit_packs(app_config).items():
        credits = _whole_credits(pack.get("credits"), pack_key)
        specs.append({
            "key": pack_definition_key(pack_key), "exclusivity_key": PACK_EXCLUSIVITY_KEY,
            "capabilities": {"pricing_label": PRICING_LABEL, "pack_key": pack_key},
            "funding": {"schema_version": 1, "period_kind": "none", "credit_amount": credits, "purchase": {
                "schema_version": 1, "line_kind": "credit_pack", "source_type": PACK_SOURCE_TYPE,
                "source_id": pack_key, "currency": currency,
                "unit_principal_minor": _price_minor(pack.get("price_usd"), pack_key), "quantity": 1,
                "components": [{"component": "credits", "credit_amount": credits}],
                "expiry": dict(PURCHASE_EXPIRY),
            }},
        })
    return specs


PACK_SOURCE_TYPE = "jaspen_credit_pack"


def define_test_catalog(session, *, approver_user_id, app_config, effective_at=None, config=None):
    """Record the D2 staging test catalog once. Returns ``[(key, version, state)]``.

    ``state`` is ``inserted`` or ``unchanged``. A key whose stored payload differs from
    the configured catalog is refused: changing an approved definition is a new,
    separately decided version. The caller commits.
    """
    from .models import User

    _refuse_production()
    require_family(config)
    approver = session.get(User, str(approver_user_id or ""))
    if approver is None:
        raise FundingRuntimeError("the approver user does not exist")
    at = _database_now(session)
    effective = at if effective_at is None else effective_at
    if effective.tzinfo is None or effective > at:
        raise FundingRuntimeError("effective_at must be timezone-aware and not in the future")
    results = []
    for spec in test_catalog_specs(app_config):
        capability_json = {"schema_version": 1, "capabilities": spec["capabilities"]}
        # Version 1 is the catalog's own record; a later Free version is a separate decision
        # (``define_free_allowance``) and does not make the catalog differ.
        existing = session.execute(
            select(EntitlementDefinition).where(EntitlementDefinition.key == spec["key"],
                                                EntitlementDefinition.version == 1)
        ).scalar_one_or_none()
        if existing is not None:
            if (existing.capability_json, existing.funding_policy_json, existing.exclusivity_key) != (
                    capability_json, spec["funding"], spec["exclusivity_key"]):
                raise FundingRuntimeError(
                    f"{spec['key']} v{existing.version} differs from the configured catalog; "
                    "a new version needs a separate decision")
            results.append((spec["key"], existing.version, "unchanged"))
            continue
        session.add(EntitlementDefinition(
            id=str(uuid.uuid4()), key=spec["key"], version=1, exclusivity_key=spec["exclusivity_key"],
            capability_json=capability_json, funding_policy_json=spec["funding"], effective_at=effective,
            approved_at=at, approved_by_user_id=approver.id, approval_evidence_reference=APPROVAL_EVIDENCE,
        ))
        session.flush()
        results.append((spec["key"], 1, "inserted"))
    return results


def define_free_allowance(session, *, approver_user_id, credits, approval_reference, config=None):
    """Record a new staging version of ``plan.free`` with another monthly allowance. Returns ``(version, state)``.

    Staging only. The new version copies the latest Free definition and changes only ``credit_amount``
    (displayed credits, a whole number); it takes effect now. Free entitlements already open keep the
    definition they were opened with, so existing accounts and their ledgers are unchanged; organizations
    whose Free entitlement opens from now on use the new version. Re-running with the same amount converges
    (``unchanged``). The caller commits.
    """
    from .billing_config import TOKENS_PER_CREDIT
    from .models import User

    _refuse_production()
    require_family(config)
    approver = session.get(User, str(approver_user_id or ""))
    if approver is None:
        raise FundingRuntimeError("the approver user does not exist")
    reference = str(approval_reference or "").strip()
    if not reference:
        raise FundingRuntimeError("an approval reference is required")
    if isinstance(credits, bool) or not isinstance(credits, int) or credits <= 0:
        raise FundingRuntimeError("the Free allowance must be a positive whole number of credits")
    key = plan_definition_key("free")
    latest = session.execute(
        select(EntitlementDefinition).where(EntitlementDefinition.key == key)
        .order_by(EntitlementDefinition.version.desc()).limit(1)
    ).scalar_one_or_none()
    if latest is None or latest.approved_at is None:
        raise FundingRuntimeError("no approved Free definition exists; record the test catalog first")
    funding = {**latest.funding_policy_json, "credit_amount": credits * TOKENS_PER_CREDIT}
    if funding == latest.funding_policy_json:
        return latest.version, "unchanged"
    at = _database_now(session)
    session.add(EntitlementDefinition(
        id=str(uuid.uuid4()), key=key, version=latest.version + 1, exclusivity_key=latest.exclusivity_key,
        capability_json=latest.capability_json, funding_policy_json=funding, effective_at=at,
        approved_at=at, approved_by_user_id=approver.id, approval_evidence_reference=reference,
    ))
    session.flush()
    return latest.version + 1, "inserted"


def offered_free_credit_amount(session, config=None):
    """The monthly Free allowance a new account receives now, in ledger units, or ``None``.

    With the credit-funding family on (staging), that is the Free definition in force, the one a newly opened
    Free entitlement binds; otherwise ``None`` and the configured catalog stands (production). Read only.
    """
    from .billing_cutover import cutover_config

    config = cutover_config() if config is None else config
    if not config.enabled(FAMILY):
        return None
    definition = current_definition(session, plan_definition_key("free"), _database_now(session))
    if definition is None:
        return None
    return int(definition.funding_policy_json["credit_amount"])


def current_definition(session, key, at):
    """The approved definition in force for ``key`` at ``at`` (highest version), or ``None``."""
    rows = session.execute(
        select(EntitlementDefinition).where(
            EntitlementDefinition.key == key, EntitlementDefinition.approved_at.is_not(None),
            EntitlementDefinition.effective_at.is_not(None),
        ).order_by(EntitlementDefinition.version.desc())
    ).scalars().all()
    for row in rows:
        effective = _utc(row.effective_at)
        retired = _utc(row.retired_at) if row.retired_at else None
        if effective <= at and (retired is None or retired > at):
            return row
    return None


def _utc(value):
    from datetime import timezone

    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


# ---------------------------------------------------------------------------
# Entitlement transitions (create_all schemas have no triggers: D10-10)
# ---------------------------------------------------------------------------

def transition_instance(session, instance, to_state, transition, at, source_id):
    """Append one Phase 4 transition under its own registry claim; idempotent."""
    key = f"runtime-entitlement:{instance.id}:{to_state}:{source_id}"
    fingerprint = _fingerprint({"instance": instance.id, "to": to_state, "source": source_id})
    try:
        registry, inserted = _claim_registry(session, TRANSITION_NAMESPACE, key, fingerprint, at)
    except RecurringAllocationRetryError as exc:
        raise FundingRetryError(str(exc)) from exc
    if not inserted:
        if registry.state == "completed" and registry.result_type == "entitlement_event":
            return registry.result_id
        raise FundingRetryError("the entitlement transition is already in progress")
    event = append_entitlement_transition(
        session, instance_id=instance.id, next_state=to_state, transition=transition, effective_at=at,
        actor_type=SYSTEM_ACTOR[0], actor_id=SYSTEM_ACTOR[1], source_type="billing_runtime",
        source_id=source_id, idempotency=registry, evidence_json={"runtime_source_id": source_id},
    )
    session.flush()
    session.refresh(instance)
    if instance.state != to_state:  # no migration trigger projected it (create_all schema)
        instance.state = to_state
        instance.last_event_id = event.id
        session.flush()
    _complete_registry_if_claimed(session, registry, completed_at=at, result_type="entitlement_event",
                                  result_id=event.id)
    return event.id


# ---------------------------------------------------------------------------
# D4 Free allowance
# ---------------------------------------------------------------------------

def period_index_at(anchor_at, at):
    """The calendar-month period of ``anchor_at`` that contains ``at``."""
    anchor, at = _utc(anchor_at), _utc(at)
    if at < anchor:
        raise FundingRuntimeError("the time precedes the account anchor")
    index = max(0, (at.year - anchor.year) * 12 + (at.month - anchor.month))
    while index > 0 and monthly_period_bounds(anchor, index)[0] > at:
        index -= 1
    while monthly_period_bounds(anchor, index)[1] <= at:
        index += 1
    return index


@dataclass(frozen=True)
class FreeAllocation:
    organization_id: str
    billing_account_id: str
    outcome: str  # inserted | duplicate | paid_plan_active | not_yet_effective | no_definition
    period_index: int | None = None
    credit_amount: int | None = None


def _active_plan_instances(session, account_id):
    return session.execute(
        select(EntitlementInstance).join(
            EntitlementDefinition, EntitlementDefinition.id == EntitlementInstance.entitlement_definition_id
        ).where(
            EntitlementInstance.billing_account_id == account_id,
            EntitlementInstance.state.in_(("scheduled", "active", "reducing")),
            EntitlementDefinition.exclusivity_key == PLAN_EXCLUSIVITY_KEY,
        )
    ).scalars().all()


def active_free_instance(session, account_id):
    for instance in _active_plan_instances(session, account_id):
        if instance.source_type == "free" and instance.state == "active":
            return instance
    return None


def allocate_free(session, context):
    """Open the organization's current monthly Free lot from its account anchor (D4). The caller commits."""
    account = lock_billing_account(session, context.billing_account_id)
    at = _database_now(session)
    index = period_index_at(account.account_anchor_at, at)
    period_start, _period_end = monthly_period_bounds(_utc(account.account_anchor_at), index)
    base = dict(organization_id=context.organization_id, billing_account_id=account.id, period_index=index)
    plan_instances = _active_plan_instances(session, account.id)
    if any(instance.source_type != "free" for instance in plan_instances):
        return FreeAllocation(outcome="paid_plan_active", **base)
    instance = next((i for i in plan_instances if i.source_type == "free"), None)
    if instance is not None:
        # An open Free entitlement keeps the definition it was opened with: a later Free version
        # applies to entitlements opened after it, never retroactively, unless an approved
        # adjustment (``adjust_free_allowance``) moved this account onto it.
        definition = session.get(EntitlementDefinition, instance.entitlement_definition_id)
        covered = _free_period(session, account.id, index)
        if covered is not None and covered.entitlement_instance_id != instance.id:
            # This period was funded under the Free entitlement the current one superseded, and the
            # adjustment funded the difference; the account-scoped period is never funded twice.
            return FreeAllocation(outcome="duplicate",
                                  credit_amount=int(definition.funding_policy_json["credit_amount"]), **base)
    else:
        definition = current_definition(session, plan_definition_key("free"), period_start)
        if definition is None:
            if current_definition(session, plan_definition_key("free"), at) is not None:
                return FreeAllocation(outcome="not_yet_effective", **base)
            return FreeAllocation(outcome="no_definition", **base)
    if instance is None:
        source_id = f"free:{account.id}:{period_start.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        instance = session.execute(select(EntitlementInstance).where(
            EntitlementInstance.billing_account_id == account.id, EntitlementInstance.source_type == "free",
            EntitlementInstance.source_id == source_id)).scalar_one_or_none()
        if instance is None:
            instance = EntitlementInstance(
                id=str(uuid.uuid4()), billing_account_id=account.id, entitlement_definition_id=definition.id,
                subscription_id=None, state="proposed", starts_at=period_start, ends_at=None,
                source_type="free", source_id=source_id, approval_evidence_reference=FREE_APPROVAL_EVIDENCE,
            )
            session.add(instance)
            session.flush()
        if instance.state == "proposed":
            transition_instance(session, instance, "scheduled", "free_allowance_approved", at, source_id)
        if instance.state == "scheduled":
            transition_instance(session, instance, "active", "free_allowance_activated", at, source_id)
    try:
        _allocation, _period, _lot, state = allocate_recurring_credits(
            session, billing_account_id=account.id, entitlement_instance_id=instance.id, period_index=index,
            opened_at=at, delivery_obligations=placeholder_obligations("credit_period_funded"),
            actor_type=SYSTEM_ACTOR[0], actor_id=SYSTEM_ACTOR[1],
        )
    except RecurringAllocationRetryError as exc:
        raise FundingRetryError(str(exc)) from exc
    except RecurringAllocationError as exc:
        raise FundingRuntimeError(str(exc)) from exc
    return FreeAllocation(outcome=state, credit_amount=int(definition.funding_policy_json["credit_amount"]),
                          **base)


# ---------------------------------------------------------------------------
# Free allowance adjustment (an approved later Free version, applied within the period)
# ---------------------------------------------------------------------------

ADJUSTMENT_NAMESPACE = "free_allowance_adjustment"
ADJUSTMENT_EVENT = "free_allowance_adjusted"
ADJUSTMENT_REASON = "free_allowance_adjustment"


@dataclass(frozen=True)
class FreeAllowanceAdjustmentResult:
    organization_id: str
    billing_account_id: str
    outcome: str  # inserted | duplicate | already_current
    period_index: int | None = None
    adjustment_id: str | None = None
    prior_period_amount: int | None = None  # what the current period held before
    credit_amount: int | None = None  # the monthly allowance now
    difference_amount: int | None = None  # funded for the rest of the current period


def _free_period(session, account_id, period_index):
    """The account's Free credit period with this index, if one was opened (one per period start)."""
    periods = session.execute(select(CreditPeriod).where(
        CreditPeriod.billing_account_id == account_id, CreditPeriod.kind == "free",
        CreditPeriod.period_index == period_index,
    )).scalars().all()
    if len(periods) > 1:
        raise FundingRuntimeError("more than one Free credit period exists for this period")
    return periods[0] if periods else None


def _period_allocated(session, period):
    """What the Free period holds now: its funded lot plus earlier adjustment lots."""
    funded = session.get(CreditLot, period.funded_lot_id) if period.funded_lot_id else None
    adjusted = sum(int(amount) for amount in session.execute(
        select(FreeAllowanceAdjustment.credit_amount).where(FreeAllowanceAdjustment.credit_period_id == period.id)
    ).scalars())
    return (int(funded.original_amount) if funded is not None else 0) + adjusted


def _adjustment_result(session, base, registry):
    adjustment = session.execute(select(FreeAllowanceAdjustment).where(
        FreeAllowanceAdjustment.idempotency_registry_id == registry.id)).scalar_one_or_none()
    if registry.state != "completed" or adjustment is None:
        raise FundingRetryError("the Free allowance adjustment is already in progress")
    return FreeAllowanceAdjustmentResult(
        outcome="duplicate", adjustment_id=adjustment.id, prior_period_amount=int(adjustment.prior_period_amount),
        credit_amount=int(adjustment.new_period_amount), difference_amount=int(adjustment.credit_amount), **base)


def adjust_free_allowance(session, context, *, approver_user_id, approval_reference):
    """Move one existing Free account onto the Free version in force, within its current period.

    An explicit administrative command: nothing calls it when a Free version is recorded, so every other
    account keeps its own version (``define_free_allowance``). For this account:

    * its current monthly period is opened first if it is not yet (``allocate_free``), so the period, its
      funded lot and its renewal date stay exactly as they are;
    * its active Free entitlement expires and a new one on the current Free version supersedes it from now;
    * the period gains one lot for the difference between the new allowance and what the period already
      holds, expiring with the period; nothing is taken away and no used credit changes;
    * later periods are funded at the new allowance by ``allocate_free`` as usual.

    Only an increase is applied. It is idempotent per account and Free version: a retry, or a concurrent
    request (serialized by the billing account lock and the idempotency claim), returns ``duplicate`` with
    the recorded result. The caller commits.
    """
    from .models import User

    _refuse_production()
    require_family()
    if context is None:
        raise FundingRuntimeError("the organization is not on the modern billing model")
    approver = session.get(User, str(approver_user_id or ""))
    if approver is None:
        raise FundingRuntimeError("the approver user does not exist")
    reference = str(approval_reference or "").strip()
    if not reference:
        raise FundingRuntimeError("an approval reference is required")
    if len(reference) > 255:
        raise FundingRuntimeError("the approval reference is longer than 255 characters")

    opened = allocate_free(session, context)
    if opened.outcome == "paid_plan_active":
        raise FundingRuntimeError("the account has a paid plan; a Free allowance applies only to Free accounts")
    if opened.outcome in ("no_definition", "not_yet_effective"):
        raise FundingRuntimeError("no Free definition is in force")

    account = lock_billing_account(session, context.billing_account_id)
    at = _database_now(session)
    index = period_index_at(account.account_anchor_at, at)
    period_start, period_end = monthly_period_bounds(_utc(account.account_anchor_at), index)
    base = dict(organization_id=context.organization_id, billing_account_id=account.id, period_index=index)
    target = current_definition(session, plan_definition_key("free"), at)
    if target is None:
        raise FundingRuntimeError("no Free definition is in force")
    new_amount = int(target.funding_policy_json["credit_amount"])
    key = f"free-allowance:{account.id}:{target.id}"

    registry = session.execute(select(IdempotencyRegistry).where(
        IdempotencyRegistry.namespace == ADJUSTMENT_NAMESPACE, IdempotencyRegistry.key == key,
    ).with_for_update()).scalar_one_or_none()
    if registry is not None:
        return _adjustment_result(session, base, registry)

    prior = active_free_instance(session, account.id)
    if prior is None:
        raise FundingRuntimeError("the account has no active Free entitlement")
    if prior.entitlement_definition_id == target.id:
        return FreeAllowanceAdjustmentResult(outcome="already_current", credit_amount=new_amount, **base)
    prior_definition = session.get(EntitlementDefinition, prior.entitlement_definition_id)
    if new_amount <= int(prior_definition.funding_policy_json["credit_amount"]):
        raise FundingRuntimeError(
            "only a larger Free allowance can be applied within the current period")
    period = _free_period(session, account.id, index)
    if period is None or period.state != "funded" or _utc(period.starts_at) != period_start:
        raise FundingRuntimeError("the current Free period is not funded")
    allocated = _period_allocated(session, period)
    difference = max(0, new_amount - allocated)

    adjustment_id = str(uuid.uuid4())
    fingerprint = _fingerprint({
        "billing_account_id": account.id, "prior_entitlement_instance_id": prior.id,
        "target_entitlement_definition_id": target.id, "credit_period_id": period.id,
        "prior_period_amount": allocated, "new_period_amount": new_amount, "credit_amount": difference,
        "approved_by_user_id": approver.id, "approval_evidence_reference": reference,
    })
    try:
        registry, inserted = _claim_registry(session, ADJUSTMENT_NAMESPACE, key, fingerprint, at)
    except RecurringAllocationRetryError as exc:
        raise FundingRetryError(str(exc)) from exc
    except RecurringAllocationError as exc:
        raise FundingRuntimeError(str(exc)) from exc
    if not inserted:
        return _adjustment_result(session, base, registry)

    try:
        event, _messages, event_state = _record_event(session, event={
            "billing_account_id": account.id,
            "event_key": f"{ADJUSTMENT_EVENT}:{adjustment_id}",
            "event_type": ADJUSTMENT_EVENT,
            "aggregate_type": "free_allowance_adjustment",
            "aggregate_id": adjustment_id,
            "occurred_at": at,
            "reference_ids": [adjustment_id, period.id, prior.id, target.id],
        }, delivery_obligations=placeholder_obligations(ADJUSTMENT_EVENT))
    except RecurringAllocationError as exc:
        raise FundingRuntimeError(str(exc)) from exc
    if event_state != "inserted":
        raise FundingRuntimeError("a new Free allowance adjustment reused an existing domain event")

    transition_instance(session, prior, "expired", "free_allowance_replaced", at, adjustment_id)
    successor = EntitlementInstance(
        id=str(uuid.uuid4()), billing_account_id=account.id, entitlement_definition_id=target.id,
        subscription_id=None, state="proposed", starts_at=at, ends_at=None, source_type="free",
        source_id=f"free-adjustment:{adjustment_id}", approval_evidence_reference=reference,
        supersedes_instance_id=prior.id,
    )
    session.add(successor)
    session.flush()
    transition_instance(session, successor, "scheduled", "free_allowance_adjustment_approved", at, adjustment_id)
    transition_instance(session, successor, "active", "free_allowance_adjustment_activated", at, adjustment_id)

    lot_id = str(uuid.uuid4()) if difference else None
    entry_id = str(uuid.uuid4()) if difference else None
    adjustment = FreeAllowanceAdjustment(
        id=adjustment_id, billing_account_id=account.id, credit_period_id=period.id,
        prior_entitlement_instance_id=prior.id, target_entitlement_instance_id=successor.id,
        idempotency_registry_id=registry.id, domain_event_id=event.id, funded_lot_id=lot_id,
        grant_entry_id=entry_id, approved_by_user_id=approver.id, approval_evidence_reference=reference,
        allocation_key=key, request_fingerprint=fingerprint, prior_period_amount=allocated,
        new_period_amount=new_amount, period_starts_at=period_start, period_ends_at=period_end,
        applied_at=at, credit_amount=difference,
    )
    session.add(adjustment)
    session.flush()
    if difference:
        evidence = {"free_allowance_adjustment_id": adjustment_id, "credit_period_id": period.id,
                    "approval_evidence_reference": reference}
        session.add(CreditLot(
            id=lot_id, billing_account_id=account.id, source_type="free_recurring", source_id=adjustment_id,
            original_amount=difference, available_at=at, expires_at=period_end, origin_evidence_json=evidence,
        ))
        session.flush()
        append_entry(session, CreditLedgerEntry(
            id=entry_id, billing_account_id=account.id, lot_id=lot_id, entry_type="grant",
            available_delta=difference, held_delta=0, idempotency_registry_id=registry.id,
            effective_at=at, actor_type="user", actor_id=approver.id,
            reason_code=ADJUSTMENT_REASON, evidence_json=evidence,
        ))
    _complete_registry_if_claimed(session, registry, completed_at=at,
                                  result_type="free_allowance_adjustment", result_id=adjustment_id)
    session.flush()
    return FreeAllowanceAdjustmentResult(
        outcome="inserted", adjustment_id=adjustment_id, prior_period_amount=allocated,
        credit_amount=new_amount, difference_amount=difference, **base)


def modern_contexts(session):
    """Every modern organization's context (organization id, billing account id), oldest first."""
    from .billing_cutover import ModernContext

    rows = session.execute(
        select(BillingModelAssignment.organization_id, BillingModelAssignment.billing_account_id)
        .join(BillingAccount, BillingAccount.id == BillingModelAssignment.billing_account_id)
        .where(BillingAccount.status == "active")
        .order_by(BillingModelAssignment.assigned_at, BillingModelAssignment.id)
    ).all()
    return [ModernContext(organization_id=o, billing_account_id=a) for o, a in rows]


def families_enabled():
    return sorted(cutover_config().families)


# ---------------------------------------------------------------------------
# Annual monthly releases (Phase 6 annual_monthly; P11-DEP-001)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AnnualRelease:
    organization_id: str
    billing_account_id: str
    outcome: str  # inserted | duplicate | no_annual_term
    period_index: int | None = None
    reapplied_cases: int = 0


def allocate_annual_release(session, context):
    """Open the current monthly release of the account's paid annual term, from its paid line.

    D-6 duty: lots newly funded from a line under an open dispute are evaluated by
    re-applying that case (Phase 9 records an event per new lot, F5). The caller commits.
    """
    from .billing_financial_effects import CASE_EVENT_TYPES, apply_financial_case_effects
    from .models import BillingSubscription, FinancialLine, FinancialTransaction
    from .models_billing_phase5 import FinancialCase, FinancialCaseEventLine

    account = lock_billing_account(session, context.billing_account_id)
    at = _database_now(session)
    base = dict(organization_id=context.organization_id, billing_account_id=account.id)
    subscription = session.execute(select(BillingSubscription).where(
        BillingSubscription.billing_account_id == account.id, BillingSubscription.processor == "stripe",
        BillingSubscription.interval == "year",
        BillingSubscription.state.in_(("active", "past_due", "cancel_at_period_end")),
    )).scalars().first()
    if subscription is None or not (_utc(subscription.term_starts_at) <= at < _utc(subscription.term_ends_at)):
        return AnnualRelease(outcome="no_annual_term", **base)
    instance = session.execute(select(EntitlementInstance).where(
        EntitlementInstance.subscription_id == subscription.id, EntitlementInstance.state == "active",
        EntitlementInstance.entitlement_definition_id == subscription.current_entitlement_definition_id,
    )).scalar_one_or_none()
    line = None if instance is None else session.execute(
        select(FinancialLine).join(FinancialTransaction, FinancialTransaction.id == FinancialLine.financial_transaction_id)
        .where(FinancialLine.entitlement_instance_id == instance.id, FinancialLine.line_kind == "subscription",
               FinancialTransaction.kind == "payment",
               FinancialTransaction.effective_at >= subscription.term_starts_at,
               FinancialTransaction.effective_at < subscription.term_ends_at)
        .order_by(FinancialTransaction.effective_at)).scalars().first()
    if line is None:
        return AnnualRelease(outcome="no_annual_term", **base)
    index = period_index_at(subscription.anchor_at, at)
    try:
        _allocation, _period, _lot, state = allocate_recurring_credits(
            session, billing_account_id=account.id, entitlement_instance_id=instance.id, period_index=index,
            opened_at=at, delivery_obligations=placeholder_obligations("credit_period_funded"),
            financial_line_id=line.id, actor_type=SYSTEM_ACTOR[0], actor_id=SYSTEM_ACTOR[1])
    except RecurringAllocationRetryError as exc:
        raise FundingRetryError(str(exc)) from exc
    except RecurringAllocationError as exc:
        raise FundingRuntimeError(str(exc)) from exc
    cases = session.execute(
        select(FinancialCase).join(FinancialCaseEventLine,
                                   FinancialCaseEventLine.financial_case_event_id == FinancialCase.current_event_id)
        .where(FinancialCase.billing_account_id == account.id, FinancialCase.case_type == "dispute",
               FinancialCase.state.in_(("opened", "pending", "lost")),
               FinancialCaseEventLine.financial_line_id == line.id)
    ).scalars().all()
    for case in cases:
        apply_financial_case_effects(
            session, billing_account_id=account.id, financial_case_id=case.id, applied_at=at,
            actor_type=SYSTEM_ACTOR[0], actor_id=SYSTEM_ACTOR[1],
            delivery_obligations=placeholder_obligations(CASE_EVENT_TYPES[case.state]))
    return AnnualRelease(outcome=state, period_index=index, reapplied_cases=len(cases), **base)
