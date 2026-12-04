"""Evidence for an approved mid-period Free allowance adjustment.

An existing Free account moves onto a later approved ``plan.free`` version (a larger monthly allowance)
mid-period. The current period keeps its own funded lot; the difference for the rest of that period is
one more ``free_recurring`` lot, and every later period is funded at the new amount. This row is the
immutable record that ties the difference lot to its period, the superseded and new Free entitlements,
the approver, and its idempotency claim and domain event. It plays the role ``upgrade_credit_allocations``
plays for a paid upgrade.
"""

import uuid

from . import db


class FreeAllowanceAdjustment(db.Model):
    """Immutable evidence for one Free allowance increase applied within the current period."""

    __tablename__ = "free_allowance_adjustments"

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    billing_account_id = db.Column(db.String(36), db.ForeignKey("billing_accounts.id", name="fk_free_adjustments_account", ondelete="RESTRICT"), nullable=False)
    credit_period_id = db.Column(db.String(36), db.ForeignKey("credit_periods.id", name="fk_free_adjustments_period", ondelete="RESTRICT"), nullable=False)
    prior_entitlement_instance_id = db.Column(db.String(36), db.ForeignKey("entitlement_instances.id", name="fk_free_adjustments_prior_instance", ondelete="RESTRICT"), nullable=False)
    target_entitlement_instance_id = db.Column(db.String(36), db.ForeignKey("entitlement_instances.id", name="fk_free_adjustments_target_instance", ondelete="RESTRICT"), nullable=False)
    idempotency_registry_id = db.Column(db.String(36), db.ForeignKey("idempotency_registry.id", name="fk_free_adjustments_registry", ondelete="RESTRICT"), nullable=False)
    domain_event_id = db.Column(db.String(36), db.ForeignKey("domain_events.id", name="fk_free_adjustments_domain_event", ondelete="RESTRICT"), nullable=False)
    funded_lot_id = db.Column(db.String(36), db.ForeignKey("credit_lots.id", name="fk_free_adjustments_lot", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"), nullable=True)
    grant_entry_id = db.Column(db.String(36), db.ForeignKey("credit_ledger_entries.id", name="fk_free_adjustments_grant", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"), nullable=True)
    approved_by_user_id = db.Column(db.String(36), db.ForeignKey("users.id", name="fk_free_adjustments_approver", ondelete="RESTRICT"), nullable=False)
    approval_evidence_reference = db.Column(db.String(255), nullable=False)
    allocation_key = db.Column(db.String(512), nullable=False)
    request_fingerprint = db.Column(db.String(64), nullable=False)
    prior_period_amount = db.Column(db.BigInteger, nullable=False)
    new_period_amount = db.Column(db.BigInteger, nullable=False)
    period_starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    period_ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    applied_at = db.Column(db.DateTime(timezone=True), nullable=False)
    credit_amount = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    __table_args__ = (
        db.CheckConstraint(
            "prior_period_amount>=0 AND new_period_amount>0 "
            "AND credit_amount=(CASE WHEN new_period_amount>prior_period_amount "
            "THEN new_period_amount-prior_period_amount ELSE 0 END) "
            "AND period_ends_at>period_starts_at AND applied_at>=period_starts_at AND applied_at<period_ends_at",
            name="ck_free_adjustments_values",
        ),
        db.CheckConstraint(
            "(credit_amount=0 AND funded_lot_id IS NULL AND grant_entry_id IS NULL) OR "
            "(credit_amount>0 AND funded_lot_id IS NOT NULL AND grant_entry_id IS NOT NULL)",
            name="ck_free_adjustments_funding_shape",
        ),
        db.CheckConstraint(
            "length(trim(allocation_key))>0 AND length(request_fingerprint)=64 "
            "AND request_fingerprint=lower(request_fingerprint) "
            "AND length(trim(approval_evidence_reference))>0",
            name="ck_free_adjustments_identity",
        ),
        db.CheckConstraint("prior_entitlement_instance_id<>target_entitlement_instance_id",
                           name="ck_free_adjustments_instances"),
        db.UniqueConstraint("allocation_key", name="uq_free_adjustments_key"),
        db.UniqueConstraint("idempotency_registry_id", name="uq_free_adjustments_registry"),
        db.UniqueConstraint("domain_event_id", name="uq_free_adjustments_domain_event"),
        db.UniqueConstraint("funded_lot_id", name="uq_free_adjustments_lot"),
        db.UniqueConstraint("grant_entry_id", name="uq_free_adjustments_grant"),
        db.UniqueConstraint("target_entitlement_instance_id", name="uq_free_adjustments_target_instance"),
        db.Index("ix_free_adjustments_period", "credit_period_id", "applied_at", "id"),
    )
