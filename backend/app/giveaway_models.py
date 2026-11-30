"""Giveaway records are independent of product accounts and marketing."""
from app import db


class Giveaway(db.Model):
    __tablename__ = 'giveaways'

    slug = db.Column(db.String(80), primary_key=True)
    state = db.Column(db.String(16), nullable=False, server_default='COMING_SOON')
    opens_at = db.Column(db.DateTime)
    closes_at = db.Column(db.DateTime)
    closed_at = db.Column(db.DateTime)
    effective_at = db.Column(db.DateTime)
    disclosures = db.Column(db.JSON)
    rules_version = db.Column(db.String(80))
    privacy_version = db.Column(db.String(80))
    prize_value_cents = db.Column(db.Integer)
    prize_items = db.Column(db.JSON)
    duplicate_count = db.Column(db.Integer, nullable=False, server_default='0')
    suspicious_count = db.Column(db.Integer, nullable=False, server_default='0')
    operational_hold = db.Column(db.Boolean, nullable=False, server_default=db.false())

    __table_args__ = (
        db.CheckConstraint("state IN ('COMING_SOON', 'OPEN', 'CLOSED')", name='ck_giveaway_state'),
        db.CheckConstraint("(state = 'COMING_SOON' AND opens_at IS NULL AND closes_at IS NULL) OR (opens_at IS NOT NULL AND closes_at IS NOT NULL AND closes_at > opens_at)", name='ck_giveaway_dates'),
        db.CheckConstraint('prize_value_cents IS NULL OR prize_value_cents > 0', name='ck_giveaway_value'),
    )


class GiveawayEntry(db.Model):
    __tablename__ = 'giveaway_entries'

    id = db.Column(db.String(36), primary_key=True)
    giveaway_slug = db.Column(db.String(80), db.ForeignKey('giveaways.slug'), nullable=False)
    identity_match_key = db.Column(db.String(64))
    email_key = db.Column(db.String(64), nullable=False)
    identity_ciphertext = db.Column(db.LargeBinary, nullable=False)
    state_code = db.Column(db.String(2))
    accepted_rules_version = db.Column(db.String(80), nullable=False)
    acknowledged_privacy_version = db.Column(db.String(80), nullable=False)
    entered_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    verified_at = db.Column(db.DateTime)
    excluded_at = db.Column(db.DateTime)
    delivery_ciphertext = db.Column(db.LargeBinary)
    token_hash = db.Column(db.String(64), unique=True)
    token_expires_at = db.Column(db.DateTime)
    mail_sent_at = db.Column(db.DateTime)
    mail_window_at = db.Column(db.DateTime)
    mail_count = db.Column(db.Integer, nullable=False, server_default='0')
    legal_hold = db.Column(db.Boolean, nullable=False, server_default=db.false())

    __table_args__ = (
        db.UniqueConstraint('giveaway_slug', 'email_key', name='uq_giveaway_entry_email'),
        db.UniqueConstraint('giveaway_slug', 'id', name='uq_giveaway_entry_scope'),
        db.Index('ix_giveaway_entries_overlap', 'giveaway_slug', 'identity_match_key'),
        db.Index('ix_giveaway_entries_delivery', 'giveaway_slug', 'mail_sent_at'),
        db.Index('ix_giveaway_entries_pool', 'giveaway_slug', 'verified_at', 'excluded_at'),
    )


class GiveawayDraw(db.Model):
    __tablename__ = 'giveaway_draws'

    id = db.Column(db.String(36), primary_key=True)
    giveaway_slug = db.Column(db.String(80), db.ForeignKey('giveaways.slug'), nullable=False)
    sequence = db.Column(db.Integer, nullable=False)
    selected_entry_id = db.Column(db.String(36), nullable=False)
    pool = db.Column(db.JSON, nullable=False)
    pool_digest = db.Column(db.String(64), nullable=False)
    pool_size = db.Column(db.Integer, nullable=False)
    chosen_index = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(32), nullable=False, server_default='SELECTED')
    drawn_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    notified_at = db.Column(db.DateTime)
    shipping_ciphertext = db.Column(db.LargeBinary)
    address_received_at = db.Column(db.DateTime)

    __table_args__ = (
        db.UniqueConstraint('giveaway_slug', 'sequence', name='uq_giveaway_draw_sequence'),
        db.UniqueConstraint('giveaway_slug', 'selected_entry_id', name='uq_giveaway_draw_entrant'),
        db.CheckConstraint('sequence > 0 AND chosen_index >= 0 AND chosen_index < pool_size', name='ck_giveaway_draw_index'),
        db.CheckConstraint(
            "status IN ('SELECTED', 'NOTIFICATION_AUTHORIZED', 'NOTIFIED', 'RESPONDED', "
            "'ELIGIBLE', 'FULFILLED', 'DECLINED', 'INELIGIBLE', 'NO_RESPONSE')",
            name='ck_giveaway_draw_status',
        ),
    )


class GiveawayAudit(db.Model):
    __tablename__ = 'giveaway_audit'

    id = db.Column(db.String(36), primary_key=True)
    giveaway_slug = db.Column(db.String(80), db.ForeignKey('giveaways.slug'), nullable=False)
    actor_id = db.Column(db.String(80), nullable=False)
    action = db.Column(db.String(40), nullable=False)
    subject_id = db.Column(db.String(36))
    details = db.Column(db.JSON)
    happened_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())

    __table_args__ = (db.Index('ix_giveaway_audit_timeline', 'giveaway_slug', 'happened_at'),)
