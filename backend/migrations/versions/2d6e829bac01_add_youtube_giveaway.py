"""Add isolated YouTube giveaway tables.

Revision ID: 2d6e829bac01
Revises: d7e9b1c3a5f8
"""
from alembic import op
import sqlalchemy as sa

revision = "2d6e829bac01"
down_revision = "d7e9b1c3a5f8"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('giveaways',
        sa.Column('slug', sa.String(length=80), nullable=False),
        sa.Column('state', sa.String(length=16), server_default='COMING_SOON', nullable=False),
        sa.Column('opens_at', sa.DateTime(), nullable=True),
        sa.Column('closes_at', sa.DateTime(), nullable=True),
        sa.Column('closed_at', sa.DateTime(), nullable=True),
        sa.Column('effective_at', sa.DateTime(), nullable=True),
        sa.Column('disclosures', sa.JSON(), nullable=True),
        sa.Column('rules_version', sa.String(length=80), nullable=True),
        sa.Column('privacy_version', sa.String(length=80), nullable=True),
        sa.Column('prize_value_cents', sa.Integer(), nullable=True),
        sa.Column('prize_items', sa.JSON(), nullable=True),
        sa.Column('duplicate_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('suspicious_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('operational_hold', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.CheckConstraint("(state = 'COMING_SOON' AND opens_at IS NULL AND closes_at IS NULL) OR (opens_at IS NOT NULL AND closes_at IS NOT NULL AND closes_at > opens_at)", name='ck_giveaway_dates'),
        sa.CheckConstraint("state IN ('COMING_SOON', 'OPEN', 'CLOSED')", name='ck_giveaway_state'),
        sa.CheckConstraint('prize_value_cents IS NULL OR prize_value_cents > 0', name='ck_giveaway_value'),
        sa.PrimaryKeyConstraint('slug')
    )
    op.create_table('giveaway_audit',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('giveaway_slug', sa.String(length=80), nullable=False),
        sa.Column('actor_id', sa.String(length=80), nullable=False),
        sa.Column('action', sa.String(length=40), nullable=False),
        sa.Column('subject_id', sa.String(length=36), nullable=True),
        sa.Column('details', sa.JSON(), nullable=True),
        sa.Column('happened_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['giveaway_slug'], ['giveaways.slug'], ),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_giveaway_audit_timeline', 'giveaway_audit', ['giveaway_slug', 'happened_at'], unique=False)
    op.create_table('giveaway_draws',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('giveaway_slug', sa.String(length=80), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('selected_entry_id', sa.String(length=36), nullable=False),
        sa.Column('pool', sa.JSON(), nullable=False),
        sa.Column('pool_digest', sa.String(length=64), nullable=False),
        sa.Column('pool_size', sa.Integer(), nullable=False),
        sa.Column('chosen_index', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='SELECTED', nullable=False),
        sa.Column('drawn_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('notified_at', sa.DateTime(), nullable=True),
        sa.Column('shipping_ciphertext', sa.LargeBinary(), nullable=True),
        sa.Column('address_received_at', sa.DateTime(), nullable=True),
        sa.CheckConstraint("status IN ('SELECTED', 'NOTIFICATION_AUTHORIZED', 'NOTIFIED', 'RESPONDED', 'ELIGIBLE', 'FULFILLED', 'DECLINED', 'INELIGIBLE', 'NO_RESPONSE')", name='ck_giveaway_draw_status'),
        sa.CheckConstraint('sequence > 0 AND chosen_index >= 0 AND chosen_index < pool_size', name='ck_giveaway_draw_index'),
        sa.ForeignKeyConstraint(['giveaway_slug'], ['giveaways.slug'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('giveaway_slug', 'selected_entry_id', name='uq_giveaway_draw_entrant'),
        sa.UniqueConstraint('giveaway_slug', 'sequence', name='uq_giveaway_draw_sequence')
    )
    op.create_table('giveaway_entries',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('giveaway_slug', sa.String(length=80), nullable=False),
        sa.Column('identity_match_key', sa.String(length=64), nullable=True),
        sa.Column('email_key', sa.String(length=64), nullable=False),
        sa.Column('identity_ciphertext', sa.LargeBinary(), nullable=False),
        sa.Column('state_code', sa.String(length=2), nullable=True),
        sa.Column('accepted_rules_version', sa.String(length=80), nullable=False),
        sa.Column('acknowledged_privacy_version', sa.String(length=80), nullable=False),
        sa.Column('entered_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column('verified_at', sa.DateTime(), nullable=True),
        sa.Column('excluded_at', sa.DateTime(), nullable=True),
        sa.Column('delivery_ciphertext', sa.LargeBinary(), nullable=True),
        sa.Column('token_hash', sa.String(length=64), nullable=True),
        sa.Column('token_expires_at', sa.DateTime(), nullable=True),
        sa.Column('mail_sent_at', sa.DateTime(), nullable=True),
        sa.Column('mail_window_at', sa.DateTime(), nullable=True),
        sa.Column('mail_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('legal_hold', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(['giveaway_slug'], ['giveaways.slug'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('giveaway_slug', 'email_key', name='uq_giveaway_entry_email'),
        sa.UniqueConstraint('giveaway_slug', 'id', name='uq_giveaway_entry_scope'),
        sa.UniqueConstraint('token_hash')
    )
    op.create_index('ix_giveaway_entries_overlap', 'giveaway_entries', ['giveaway_slug', 'identity_match_key'], unique=False)
    op.create_index('ix_giveaway_entries_delivery', 'giveaway_entries', ['giveaway_slug', 'mail_sent_at'], unique=False)
    op.create_index('ix_giveaway_entries_pool', 'giveaway_entries', ['giveaway_slug', 'verified_at', 'excluded_at'], unique=False)
    campaigns = sa.table("giveaways", sa.column("slug", sa.String()))
    op.bulk_insert(campaigns, [{"slug": "youtube-500"}])


def downgrade():
    op.drop_index('ix_giveaway_entries_pool', table_name='giveaway_entries')
    op.drop_index('ix_giveaway_entries_overlap', table_name='giveaway_entries')
    op.drop_index('ix_giveaway_entries_delivery', table_name='giveaway_entries')
    op.drop_table('giveaway_entries')
    op.drop_table('giveaway_draws')
    op.drop_index('ix_giveaway_audit_timeline', table_name='giveaway_audit')
    op.drop_table('giveaway_audit')
    op.drop_table('giveaways')
