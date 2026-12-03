"""Record prompt-cache input on provider calls, and price it in the settlement guard.

Adds two nullable columns to ``ai_provider_call_usage``:

* ``cache_write_input_tokens``: input the provider wrote to its prompt cache;
* ``cache_read_input_tokens``: input the provider served from its prompt cache.

``input_tokens`` keeps its meaning: the provider-reported uncached input. Existing
rows are untouched (both columns NULL), so the table stays append-only; adding a
column changes no row.

On PostgreSQL, ``phase12_ledger_guard`` (a settlement never exceeds the delivered
attempt's priced usage) now also prices cached input at the bound rate entry's
own cache rates (``cache_tool_rate_json``). Without that, an honest settlement of a
cached call would be refused. A version without cache rates prices cached input at
zero here, which only makes the guard stricter; the service refuses to record
cached input for such a version at all.

Downgrade refuses while any call recorded cached input.

Revision ID: a9c1e3b5d7f2
Revises: d7e9b1c3a5f8
"""

from alembic import op
import sqlalchemy as sa


revision = "a9c1e3b5d7f2"
down_revision = "d7e9b1c3a5f8"
branch_labels = None
depends_on = None

CACHE_CHECK = (
    "(cache_write_input_tokens IS NULL OR (cache_write_input_tokens > 0 AND usage_label != 'unknown')) "
    "AND (cache_read_input_tokens IS NULL OR (cache_read_input_tokens > 0 AND usage_label != 'unknown'))"
)
CACHE_CHECK_NAME = "ck_ai_provider_call_usage_cache_tokens"

UNCACHED_PRICE = "u.input_tokens * r.input_rate + u.output_tokens * r.output_rate"
CACHED_PRICE = (
    "u.input_tokens * r.input_rate + u.output_tokens * r.output_rate"
    " + COALESCE(u.cache_write_input_tokens, 0)"
    " * COALESCE((r.cache_tool_rate_json->>'cache_write_5m_input')::numeric, 0)"
    " + COALESCE(u.cache_read_input_tokens, 0)"
    " * COALESCE((r.cache_tool_rate_json->>'cache_read_input')::numeric, 0)"
)


class CachedUsageRecordedError(RuntimeError):
    """Downgrade refuses to discard recorded cache usage."""


def _ledger_guard(price_expression):
    # A literal copy of c8e0a2b4d6f1's function with only the priced expression varied.
    return f"""
        CREATE OR REPLACE FUNCTION phase12_ledger_guard() RETURNS trigger AS $$
        DECLARE
            bound_state VARCHAR(24);
            bound_expires TIMESTAMPTZ;
            bound_pricing VARCHAR(36);
            attempt INTEGER;
            conversion NUMERIC;
            priced NUMERIC;
            settled NUMERIC;
        BEGIN
            SELECT state, expires_at, pricing_policy_version_id
            INTO bound_state, bound_expires, bound_pricing
            FROM ai_billing_operations WHERE operation_id = NEW.operation_id;
            IF bound_state IS DISTINCT FROM 'authorized' OR clock_timestamp() >= bound_expires THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'AI reservations and settlements require an authorized Phase 12 operation with a live lease';
            END IF;
            IF NEW.entry_type = 'settlement' THEN
                attempt := CASE WHEN (NEW.evidence_json->>'delivered_attempt_number') ~ '^[0-9]+$'
                                THEN (NEW.evidence_json->>'delivered_attempt_number')::integer END;
                IF attempt IS NULL OR EXISTS (
                    SELECT 1 FROM ai_provider_call_usage
                    WHERE operation_id = NEW.operation_id AND attempt_number = attempt AND usage_label <> 'reported'
                ) OR NOT EXISTS (
                    SELECT 1 FROM ai_provider_call_usage u
                    WHERE u.operation_id = NEW.operation_id AND u.attempt_number = attempt
                      AND u.outcome = 'succeeded'
                      AND u.call_index = (SELECT max(call_index) FROM ai_provider_call_usage
                                          WHERE operation_id = NEW.operation_id AND attempt_number = attempt)
                ) THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'a settlement requires reported usage of the delivered attempt';
                END IF;
                -- Exact: credits <= ceil(priced / 1e6) <=> (credits - 1) * 1e6 < priced.
                SELECT (conversion_json->>'credits_per_provider_usd')::numeric INTO conversion
                FROM pricing_policy_versions WHERE id = bound_pricing;
                SELECT SUM({price_expression}) * conversion
                INTO priced
                FROM ai_provider_call_usage u
                JOIN provider_rate_entries r ON r.id = u.provider_rate_entry_id
                WHERE u.operation_id = NEW.operation_id AND u.attempt_number = attempt
                  AND r.pricing_policy_version_id = bound_pricing;
                SELECT COALESCE(-SUM(held_delta), 0) - NEW.held_delta INTO settled
                FROM credit_ledger_entries
                WHERE operation_id = NEW.operation_id AND entry_type = 'settlement';
                IF priced IS NULL OR (settled - 1) * 1000000 >= priced THEN
                    RAISE EXCEPTION USING ERRCODE = '23514',
                        MESSAGE = 'a settlement cannot exceed the delivered attempt''s priced usage';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql
    """


def upgrade():
    bind = op.get_bind()
    op.add_column("ai_provider_call_usage", sa.Column("cache_write_input_tokens", sa.BigInteger(), nullable=True))
    if bind.dialect.name == "postgresql":
        op.add_column("ai_provider_call_usage", sa.Column("cache_read_input_tokens", sa.BigInteger(), nullable=True))
        op.create_check_constraint(CACHE_CHECK_NAME, "ai_provider_call_usage", CACHE_CHECK)
        op.execute(_ledger_guard(CACHED_PRICE))
    else:
        # SQLite cannot add a table constraint without rebuilding the table, which would drop the immutability
        # triggers; a named CHECK on the added column is the same constraint and keeps the table as it is.
        op.execute(
            "ALTER TABLE ai_provider_call_usage ADD COLUMN cache_read_input_tokens BIGINT "
            f"CONSTRAINT {CACHE_CHECK_NAME} CHECK ({CACHE_CHECK})"
        )


def downgrade():
    bind = op.get_bind()
    recorded = bind.execute(sa.text(
        "SELECT count(*) FROM ai_provider_call_usage "
        "WHERE cache_write_input_tokens IS NOT NULL OR cache_read_input_tokens IS NOT NULL"
    )).scalar()
    if recorded:
        raise CachedUsageRecordedError("cached provider usage is recorded; it cannot be discarded")
    if bind.dialect.name == "postgresql":
        op.execute(_ledger_guard(UNCACHED_PRICE))
        op.drop_constraint(CACHE_CHECK_NAME, "ai_provider_call_usage", type_="check")
        op.drop_column("ai_provider_call_usage", "cache_read_input_tokens")
        op.drop_column("ai_provider_call_usage", "cache_write_input_tokens")
    else:
        # Both columns are named in the CHECK, so SQLite drops them only by rebuilding the table (empty of
        # cached rows, as checked above). A rebuild drops the table's triggers: restore Phase 12's two
        # immutability triggers (literal copies of c8e0a2b4d6f1's statements). Other tables' triggers name this
        # table, so the rebuild's final rename runs in SQLite's legacy rename mode, which leaves them as written.
        op.execute("PRAGMA legacy_alter_table=ON")
        try:
            with op.batch_alter_table("ai_provider_call_usage", recreate="always") as batch:
                batch.drop_constraint(CACHE_CHECK_NAME, type_="check")
                batch.drop_column("cache_read_input_tokens")
                batch.drop_column("cache_write_input_tokens")
        finally:
            op.execute("PRAGMA legacy_alter_table=OFF")
        for action in ("update", "delete"):
            op.execute(
                f"CREATE TRIGGER IF NOT EXISTS trg_phase12_usage_{action} BEFORE {action.upper()} "
                "ON ai_provider_call_usage BEGIN SELECT RAISE(ABORT, 'Phase 12 evidence is immutable'); END"
            )
