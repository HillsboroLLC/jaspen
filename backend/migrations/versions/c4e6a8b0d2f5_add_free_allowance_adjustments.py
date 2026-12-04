"""Add Free allowance adjustment evidence (a later Free version applied within the current period).

An approved administrative command moves one existing Free account onto a later approved ``plan.free``
version. The current period keeps its funded lot; the difference for the rest of the period is one more
``free_recurring`` lot whose source is a ``free_allowance_adjustments`` row, the way a Phase 7 paid
upgrade's proration lot is sourced by ``upgrade_credit_allocations``. Later periods are funded at the new
amount by the ordinary Phase 6 allocation.

PostgreSQL:

* ``free_adjustment_guard`` (deferred constraint trigger) checks each row against its period, the expired
  prior and active successor Free entitlements, the approved target definition, the period's existing
  allocation, its completed idempotency claim, its domain event with a communication obligation, and (when
  it funds credit) its lot and grant entry.
* The row is immutable and cannot be truncated.
* The Phase 6 recurring lot, grant and final guards accept a ``free_recurring`` lot only when such a row
  matches it exactly; every other recurring lot is checked as before. The live function bodies are patched
  in place (exactly one anchor each), so earlier patches (Phase 11 term expiry, Phase 14 openings) stay.

SQLite: the table and its immutability triggers. As with Phase 7 upgrade lots, the SQLite recurring-lot
trigger is unchanged (SQLite is a development database, not a billing runtime).

Downgrade refuses while any adjustment is recorded, then restores the guard bodies exactly.

Revision ID: c4e6a8b0d2f5
Revises: a9c1e3b5d7f2
"""

from alembic import op
import sqlalchemy as sa


revision = "c4e6a8b0d2f5"
down_revision = "a9c1e3b5d7f2"
branch_labels = None
depends_on = None

TABLE = "free_allowance_adjustments"


class FreeAllowanceAdjustmentsRecordedError(RuntimeError):
    """Downgrade refuses to discard recorded adjustment evidence."""


# (function, anchor, text inserted after the anchor). Each anchor occurs exactly once in the live body.
PG_PATCHES = (
    ("phase6_recurring_lot_guard",
     "ELSE a.period_ends_at END)) THEN RETURN NEW; END IF;",
     "\n      IF NEW.source_type='free_recurring' AND EXISTS (SELECT 1 FROM free_allowance_adjustments f "
     "WHERE f.id=NEW.source_id AND f.billing_account_id=NEW.billing_account_id AND f.funded_lot_id=NEW.id "
     "AND f.credit_amount=NEW.original_amount AND f.applied_at=NEW.available_at "
     "AND f.period_ends_at=NEW.expires_at) THEN RETURN NEW; END IF;"),
    ("phase6_recurring_entry_guard",
     "a.idempotency_registry_id=NEW.idempotency_registry_id) THEN RETURN NEW; END IF;",
     "\n      IF NEW.entry_type='grant' AND lot_row.source_type='free_recurring' AND EXISTS ("
     "SELECT 1 FROM free_allowance_adjustments f WHERE f.id=lot_row.source_id AND f.grant_entry_id=NEW.id "
     "AND f.billing_account_id=NEW.billing_account_id AND f.idempotency_registry_id=NEW.idempotency_registry_id"
     ") THEN RETURN NEW; END IF;"),
    ("phase6_recurring_effect_final_guard",
     "a upgrade_credit_allocations%ROWTYPE;",
     " fa free_allowance_adjustments%ROWTYPE;"),
)
# Inserted before the anchor (the Phase 6 period branch of the final guard).
PG_FINAL_ANCHOR = "      SELECT * INTO p FROM credit_periods WHERE id=lot_row.source_id;"
PG_FINAL_BLOCK = (
    "      SELECT * INTO fa FROM free_allowance_adjustments WHERE id=lot_row.source_id;\n"
    "      IF fa.id IS NOT NULL THEN\n"
    "        IF lot_row.source_type<>'free_recurring' OR fa.funded_lot_id<>lot_row.id\n"
    "          OR fa.credit_amount<>lot_row.original_amount OR fa.billing_account_id<>lot_row.billing_account_id THEN\n"
    "          RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='free allowance adjustment transaction is incomplete';\n"
    "        END IF;\n"
    "        RETURN NEW;\n"
    "      END IF;\n"
)

PG_GUARDS = """
CREATE FUNCTION free_adjustment_guard() RETURNS trigger AS $$
DECLARE period_row credit_periods%ROWTYPE; prior_row entitlement_instances%ROWTYPE;
  target_row entitlement_instances%ROWTYPE; definition_row entitlement_definitions%ROWTYPE;
  lot_row credit_lots%ROWTYPE; entry_row credit_ledger_entries%ROWTYPE; allocated bigint;
BEGIN
  SELECT * INTO period_row FROM credit_periods WHERE id=NEW.credit_period_id;
  SELECT * INTO prior_row FROM entitlement_instances WHERE id=NEW.prior_entitlement_instance_id;
  SELECT * INTO target_row FROM entitlement_instances WHERE id=NEW.target_entitlement_instance_id;
  SELECT * INTO definition_row FROM entitlement_definitions WHERE id=target_row.entitlement_definition_id;
  SELECT COALESCE((SELECT l.original_amount FROM credit_lots l WHERE l.id=period_row.funded_lot_id), 0)
    + COALESCE((SELECT sum(f.credit_amount) FROM free_allowance_adjustments f
                WHERE f.credit_period_id=NEW.credit_period_id AND f.id<>NEW.id AND f.applied_at<=NEW.applied_at), 0)
    INTO allocated;
  IF period_row.id IS NULL OR period_row.billing_account_id<>NEW.billing_account_id OR period_row.kind<>'free'
    OR period_row.state<>'funded' OR period_row.starts_at<>NEW.period_starts_at OR period_row.ends_at<>NEW.period_ends_at
    OR prior_row.id IS NULL OR prior_row.billing_account_id<>NEW.billing_account_id OR prior_row.source_type<>'free'
    OR prior_row.state<>'expired'
    OR target_row.id IS NULL OR target_row.billing_account_id<>NEW.billing_account_id OR target_row.source_type<>'free'
    OR target_row.state<>'active' OR target_row.supersedes_instance_id IS DISTINCT FROM prior_row.id
    OR target_row.starts_at<>NEW.applied_at
    OR target_row.approval_evidence_reference IS DISTINCT FROM NEW.approval_evidence_reference
    OR definition_row.id IS NULL OR definition_row.approved_at IS NULL
    OR (definition_row.funding_policy_json::jsonb->>'credit_amount')::bigint<>NEW.new_period_amount
    OR NEW.prior_period_amount<>allocated
    OR NOT EXISTS (SELECT 1 FROM users u WHERE u.id=NEW.approved_by_user_id)
    OR NOT EXISTS (SELECT 1 FROM idempotency_registry r WHERE r.id=NEW.idempotency_registry_id
      AND r.namespace='free_allowance_adjustment' AND r.key=NEW.allocation_key
      AND r.request_fingerprint=NEW.request_fingerprint AND r.state='completed'
      AND r.result_type='free_allowance_adjustment' AND r.result_id=NEW.id)
    OR NOT EXISTS (SELECT 1 FROM domain_events e JOIN communication_outbox o ON o.domain_event_id=e.id
      WHERE e.id=NEW.domain_event_id AND e.billing_account_id=NEW.billing_account_id
        AND e.event_type='free_allowance_adjusted' AND e.aggregate_type='free_allowance_adjustment'
        AND e.aggregate_id=NEW.id AND o.billing_account_id=NEW.billing_account_id)
  THEN
    RAISE EXCEPTION USING ERRCODE='23514',
      MESSAGE='free allowance adjustment lacks matching period, entitlement, approval, or communication evidence';
  END IF;
  IF NEW.credit_amount>0 THEN
    SELECT * INTO lot_row FROM credit_lots WHERE id=NEW.funded_lot_id;
    SELECT * INTO entry_row FROM credit_ledger_entries WHERE id=NEW.grant_entry_id;
    IF lot_row.id IS NULL OR lot_row.billing_account_id<>NEW.billing_account_id
      OR lot_row.source_type<>'free_recurring' OR lot_row.source_id<>NEW.id
      OR lot_row.original_amount<>NEW.credit_amount OR lot_row.available_at<>NEW.applied_at
      OR lot_row.expires_at IS DISTINCT FROM NEW.period_ends_at
      OR entry_row.id IS NULL OR entry_row.lot_id<>lot_row.id OR entry_row.entry_type<>'grant'
      OR entry_row.available_delta<>NEW.credit_amount OR entry_row.held_delta<>0
      OR entry_row.idempotency_registry_id<>NEW.idempotency_registry_id THEN
      RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='free allowance adjustment funding does not match its evidence';
    END IF;
  END IF;
  RETURN NEW;
END; $$ LANGUAGE plpgsql;
CREATE CONSTRAINT TRIGGER trg_free_adjustment_guard AFTER INSERT ON free_allowance_adjustments
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION free_adjustment_guard();
CREATE FUNCTION free_adjustment_reject_change() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='free allowance adjustment evidence is immutable'; END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_free_adjustment_immutable BEFORE UPDATE OR DELETE ON free_allowance_adjustments
  FOR EACH ROW EXECUTE FUNCTION free_adjustment_reject_change();
CREATE TRIGGER trg_free_adjustment_no_truncate BEFORE TRUNCATE ON free_allowance_adjustments
  FOR EACH STATEMENT EXECUTE FUNCTION free_adjustment_reject_change();
"""


def _create_table():
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("billing_account_id", sa.String(36), nullable=False),
        sa.Column("credit_period_id", sa.String(36), nullable=False),
        sa.Column("prior_entitlement_instance_id", sa.String(36), nullable=False),
        sa.Column("target_entitlement_instance_id", sa.String(36), nullable=False),
        sa.Column("idempotency_registry_id", sa.String(36), nullable=False),
        sa.Column("domain_event_id", sa.String(36), nullable=False),
        sa.Column("funded_lot_id", sa.String(36), nullable=True),
        sa.Column("grant_entry_id", sa.String(36), nullable=True),
        sa.Column("approved_by_user_id", sa.String(36), nullable=False),
        sa.Column("approval_evidence_reference", sa.String(255), nullable=False),
        sa.Column("allocation_key", sa.String(512), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("prior_period_amount", sa.BigInteger(), nullable=False),
        sa.Column("new_period_amount", sa.BigInteger(), nullable=False),
        sa.Column("period_starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("credit_amount", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "prior_period_amount>=0 AND new_period_amount>0 "
            "AND credit_amount=(CASE WHEN new_period_amount>prior_period_amount "
            "THEN new_period_amount-prior_period_amount ELSE 0 END) "
            "AND period_ends_at>period_starts_at AND applied_at>=period_starts_at AND applied_at<period_ends_at",
            name="ck_free_adjustments_values"),
        sa.CheckConstraint(
            "(credit_amount=0 AND funded_lot_id IS NULL AND grant_entry_id IS NULL) OR "
            "(credit_amount>0 AND funded_lot_id IS NOT NULL AND grant_entry_id IS NOT NULL)",
            name="ck_free_adjustments_funding_shape"),
        sa.CheckConstraint(
            "length(trim(allocation_key))>0 AND length(request_fingerprint)=64 "
            "AND request_fingerprint=lower(request_fingerprint) "
            "AND length(trim(approval_evidence_reference))>0",
            name="ck_free_adjustments_identity"),
        sa.CheckConstraint("prior_entitlement_instance_id<>target_entitlement_instance_id",
                           name="ck_free_adjustments_instances"),
        sa.ForeignKeyConstraint(["billing_account_id"], ["billing_accounts.id"], name="fk_free_adjustments_account", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["credit_period_id"], ["credit_periods.id"], name="fk_free_adjustments_period", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["prior_entitlement_instance_id"], ["entitlement_instances.id"], name="fk_free_adjustments_prior_instance", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["target_entitlement_instance_id"], ["entitlement_instances.id"], name="fk_free_adjustments_target_instance", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["idempotency_registry_id"], ["idempotency_registry.id"], name="fk_free_adjustments_registry", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["domain_event_id"], ["domain_events.id"], name="fk_free_adjustments_domain_event", ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["funded_lot_id"], ["credit_lots.id"], name="fk_free_adjustments_lot", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"),
        sa.ForeignKeyConstraint(["grant_entry_id"], ["credit_ledger_entries.id"], name="fk_free_adjustments_grant", ondelete="RESTRICT", deferrable=True, initially="DEFERRED"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], name="fk_free_adjustments_approver", ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name="pk_free_allowance_adjustments"),
        sa.UniqueConstraint("allocation_key", name="uq_free_adjustments_key"),
        sa.UniqueConstraint("idempotency_registry_id", name="uq_free_adjustments_registry"),
        sa.UniqueConstraint("domain_event_id", name="uq_free_adjustments_domain_event"),
        sa.UniqueConstraint("funded_lot_id", name="uq_free_adjustments_lot"),
        sa.UniqueConstraint("grant_entry_id", name="uq_free_adjustments_grant"),
        sa.UniqueConstraint("target_entitlement_instance_id", name="uq_free_adjustments_target_instance"),
    )
    op.create_index("ix_free_adjustments_period", TABLE, ["credit_period_id", "applied_at", "id"])


def _replace_once(text, old, new, what):
    if text.count(old) != 1:
        raise RuntimeError(f"{what} is not in the form this revision expects")
    return text.replace(old, new)


def _pg_body(bind, name):
    rows = bind.execute(sa.text(
        "SELECT prosrc FROM pg_proc WHERE proname=:name AND pronamespace = current_schema()::regnamespace"
    ), {"name": name}).scalars().all()
    if len(rows) != 1:
        raise RuntimeError(f"guard function {name} was not found exactly once")
    return rows[0]


def _pg_define(name, body):
    if "$free_adjustment$" in body:
        raise RuntimeError(f"guard function {name} cannot be quoted")
    op.execute(f"CREATE OR REPLACE FUNCTION {name}() RETURNS trigger AS $free_adjustment${body}$free_adjustment$ "
               "LANGUAGE plpgsql")


def _pg_patch(forward):
    bind = op.get_bind()
    bodies = {name: _pg_body(bind, name) for name, _anchor, _text in PG_PATCHES}
    for name, anchor, text in PG_PATCHES:
        old, new = (anchor, anchor + text) if forward else (anchor + text, anchor)
        bodies[name] = _replace_once(bodies[name], old, new, f"guard function {name}")
    final = "phase6_recurring_effect_final_guard"
    old, new = (PG_FINAL_ANCHOR, PG_FINAL_BLOCK + PG_FINAL_ANCHOR) if forward \
        else (PG_FINAL_BLOCK + PG_FINAL_ANCHOR, PG_FINAL_ANCHOR)
    bodies[final] = _replace_once(bodies[final], old, new, f"guard function {final}")
    for name, body in bodies.items():
        _pg_define(name, body)


def upgrade():
    bind = op.get_bind()
    _create_table()
    if bind.dialect.name == "postgresql":
        op.execute(PG_GUARDS)
        _pg_patch(forward=True)
    else:
        for action in ("update", "delete"):
            op.execute(
                f"CREATE TRIGGER trg_free_adjustment_{action} BEFORE {action.upper()} ON {TABLE} "
                "BEGIN SELECT RAISE(ABORT,'free allowance adjustment evidence is immutable'); END")


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text(f"SELECT count(*) FROM {TABLE}")).scalar():
        raise FreeAllowanceAdjustmentsRecordedError(
            "Free allowance adjustments are recorded; their evidence cannot be discarded")
    if bind.dialect.name == "postgresql":
        _pg_patch(forward=False)
        op.execute(f"DROP TRIGGER trg_free_adjustment_no_truncate ON {TABLE}")
        op.execute(f"DROP TRIGGER trg_free_adjustment_immutable ON {TABLE}")
        op.execute(f"DROP TRIGGER trg_free_adjustment_guard ON {TABLE}")
        op.execute("DROP FUNCTION free_adjustment_reject_change()")
        op.execute("DROP FUNCTION free_adjustment_guard()")
    else:
        for action in ("update", "delete"):
            op.execute(f"DROP TRIGGER IF EXISTS trg_free_adjustment_{action}")
    op.drop_index("ix_free_adjustments_period", table_name=TABLE)
    op.drop_table(TABLE)
