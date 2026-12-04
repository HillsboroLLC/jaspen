# backend/app/models.py

import json
import uuid
from datetime import datetime, timezone
from . import db


class Lead(db.Model):
    __tablename__ = 'leads'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    email = db.Column(db.String(255), nullable=False, index=True)
    normalized_email = db.Column(db.String(255), nullable=False, unique=True, index=True)
    source = db.Column(db.String(80), nullable=False, default='unknown')
    first_name = db.Column(db.String(120), nullable=True)
    last_name = db.Column(db.String(120), nullable=True)
    company = db.Column(db.String(160), nullable=True)
    title = db.Column(db.String(160), nullable=True)
    utm_source = db.Column(db.String(120), nullable=True)
    utm_medium = db.Column(db.String(120), nullable=True)
    utm_campaign = db.Column(db.String(160), nullable=True)
    referrer = db.Column(db.String(512), nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    __table_args__ = (
        db.Index('ix_leads_source_created_at', 'source', 'created_at'),
    )


class LeadAttributionEvent(db.Model):
    __tablename__ = 'lead_attribution_events'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    lead_id = db.Column(
        db.String(36),
        db.ForeignKey('leads.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    source = db.Column(db.String(80), nullable=False, default='unknown', index=True)
    first_name = db.Column(db.String(120), nullable=True)
    last_name = db.Column(db.String(120), nullable=True)
    company = db.Column(db.String(160), nullable=True)
    title = db.Column(db.String(160), nullable=True)
    utm_source = db.Column(db.String(120), nullable=True)
    utm_medium = db.Column(db.String(120), nullable=True)
    utm_campaign = db.Column(db.String(160), nullable=True)
    referrer = db.Column(db.String(512), nullable=True)
    marketing_opt_in = db.Column(db.Boolean, nullable=False, default=False)
    email_delivery_requested = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    __table_args__ = (
        db.Index('ix_lead_attribution_source_created', 'source', 'created_at'),
    )


class EnterpriseInquiry(db.Model):
    __tablename__ = 'enterprise_inquiries'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = db.Column(db.String(36), db.ForeignKey('leads.id', ondelete='CASCADE'), nullable=False, index=True)
    attribution_event_id = db.Column(db.Integer, db.ForeignKey('lead_attribution_events.id', ondelete='SET NULL'), nullable=True, index=True)
    phone = db.Column(db.String(40), nullable=True)
    preferred_contact = db.Column(db.String(20), nullable=True)
    comments = db.Column(db.Text, nullable=True)
    participants = db.Column(db.Integer, nullable=False)
    teams = db.Column(db.Integer, nullable=False)
    usage = db.Column(db.String(20), nullable=False)
    requirements_json = db.Column(db.Text, nullable=False, default='[]')
    hourly_cost = db.Column(db.Numeric(10, 2), nullable=True)
    recommendation = db.Column(db.String(80), nullable=False)
    annual_low = db.Column(db.Integer, nullable=True)
    annual_high = db.Column(db.Integer, nullable=True)
    source_url = db.Column(db.String(1024), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    @property
    def requirements(self):
        try:
            return json.loads(self.requirements_json or '[]')
        except (TypeError, ValueError):
            return []


class LeadEmailDelivery(db.Model):
    __tablename__ = 'lead_email_deliveries'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    lead_id = db.Column(
        db.String(36),
        db.ForeignKey('leads.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    attribution_event_id = db.Column(
        db.Integer,
        db.ForeignKey('lead_attribution_events.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    email = db.Column(db.String(255), nullable=False, index=True)
    email_type = db.Column(db.String(80), nullable=False, index=True)
    status = db.Column(db.String(32), nullable=False, default='sent', index=True)
    provider_message = db.Column(db.String(255), nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    sent_at = db.Column(db.DateTime, nullable=True)


class LeadDecisionProfile(db.Model):
    __tablename__ = 'lead_decision_profiles'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    lead_id = db.Column(
        db.String(36),
        db.ForeignKey('leads.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    attribution_event_id = db.Column(
        db.Integer,
        db.ForeignKey('lead_attribution_events.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    email = db.Column(db.String(255), nullable=False, index=True)
    normalized_email = db.Column(db.String(255), nullable=False, index=True)
    source = db.Column(db.String(80), nullable=False, default='decision-style-assessment', index=True)
    answers = db.Column(db.JSON, nullable=False)
    client_style_key = db.Column(db.String(80), nullable=True)
    verified_style_key = db.Column(db.String(80), nullable=False, index=True)
    style_name = db.Column(db.String(120), nullable=False)
    is_fallback = db.Column(db.Boolean, nullable=False, default=False)
    affinity = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    completed_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )
    version = db.Column(db.Integer, nullable=False, default=1)
    is_current = db.Column(db.Boolean, nullable=False, default=True, index=True)

    __table_args__ = (
        db.Index('ix_lead_decision_profiles_user_current', 'user_id', 'is_current'),
        db.Index('ix_lead_decision_profiles_email_current', 'normalized_email', 'is_current'),
    )


class LeadDecisionProfileResponse(db.Model):
    __tablename__ = 'lead_decision_profile_responses'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    decision_profile_id = db.Column(
        db.Integer,
        db.ForeignKey('lead_decision_profiles.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    question_id = db.Column(db.String(80), nullable=False)
    answer_id = db.Column(db.String(80), nullable=False)
    question = db.Column(db.Text, nullable=False)
    tendency = db.Column(db.String(120), nullable=False)
    answer_label = db.Column(db.String(255), nullable=False)
    meaning = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    __table_args__ = (
        db.UniqueConstraint('decision_profile_id', 'question_id', name='uq_decision_profile_response_question'),
    )


class EmailSuppression(db.Model):
    __tablename__ = 'email_suppressions'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    email = db.Column(db.String(255), nullable=False, index=True)
    normalized_email = db.Column(db.String(255), nullable=False, index=True)
    scope = db.Column(db.String(32), nullable=False, default='marketing', index=True)
    reason = db.Column(db.String(120), nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    __table_args__ = (
        db.UniqueConstraint('normalized_email', 'scope', name='uq_email_suppressions_email_scope'),
    )


class User(db.Model):
    __tablename__ = 'users'

    # Use UUID strings for primary keys
    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )

    # Core user fields
    email = db.Column(db.String(255), unique=True, nullable=False)
    name = db.Column(db.String(255), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    industry = db.Column(db.String(120), nullable=True)
    company_size = db.Column(db.String(32), nullable=True)

    # Stripe integration
    stripe_customer_id = db.Column(db.String(255), nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True)
    subscription_status = db.Column(db.String(32), nullable=True)
    active_organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )

    # Subscription & seat limits
    subscription_plan = db.Column(
        db.String(50),
        nullable=False,
        default='free'
    )
    seat_limit = db.Column(
        db.Integer,
        nullable=False,
        default=1
    )
    max_seats = db.Column(
        db.Integer,
        nullable=False,
        default=1
    )
    unlimited_analysis = db.Column(
        db.Boolean,
        nullable=False,
        default=False
    )
    max_concurrent_sessions = db.Column(
        db.Integer,
        nullable=True
    )

    # Credits
    # None = unlimited, else track remaining
    credits_remaining = db.Column(
        db.Integer,
        nullable=True,
        default=500
    )
    credits_reset_at = db.Column(
        db.DateTime,
        nullable=True,
    )
    failed_login_attempts = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )
    locked_until = db.Column(
        db.DateTime,
        nullable=True,
    )
    mfa_secret = db.Column(
        db.String(512),
        nullable=True,
    )
    mfa_enabled = db.Column(
        db.Boolean,
        default=False,
        nullable=False,
    )
    mfa_backup_codes = db.Column(
        db.JSON,
        nullable=True,
    )
    auth_token_version = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )
    email_verified = db.Column(
        db.Boolean,
        nullable=False,
        default=False,
    )
    email_verified_at = db.Column(
        db.DateTime,
        nullable=True,
    )
    email_verification_sent_at = db.Column(
        db.DateTime,
        nullable=True,
    )
    password_reset_requested_at = db.Column(
        db.DateTime,
        nullable=True,
    )
    password_reset_version = db.Column(
        db.Integer,
        nullable=False,
        default=0,
    )
    access_approval_status = db.Column(
        db.String(32),
        nullable=False,
        default='approved',
    )
    access_approved_at = db.Column(
        db.DateTime,
        nullable=True,
    )
    access_reviewed_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    deactivated_at = db.Column(
        db.DateTime,
        nullable=True,
    )
    deactivated_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    deactivation_reason = db.Column(
        db.String(500),
        nullable=True,
    )
    recovery_expires_at = db.Column(
        db.DateTime,
        nullable=True,
    )

    # Referrals & feedback
    referral_code = db.Column(
        db.String(36),
        unique=True,
        nullable=False,
        default=lambda: str(uuid.uuid4())
    )
    referrals_earned = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )
    feedback_earned = db.Column(
        db.Integer,
        nullable=False,
        default=0
    )
    referred_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    signup_referral_code_used = db.Column(
        db.String(36),
        nullable=True,
    )
    ui_preferences = db.Column(
        db.JSON,
        nullable=True,
        default=dict,
    )

    # Timestamps
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )

    def to_dict(self):
        return {
            'id': self.id,
            'email': self.email,
            'name': self.name,
            'industry': self.industry,
            'company_size': self.company_size,
            'subscription_plan': self.subscription_plan,
            'seat_limit': self.seat_limit,
            'max_seats': self.max_seats,
            'unlimited_analysis': self.unlimited_analysis,
            'max_concurrent_sessions': self.max_concurrent_sessions,
            'credits_remaining': self.credits_remaining,
            'credits_reset_at': self.credits_reset_at.isoformat() if self.credits_reset_at else None,
            'auth_token_version': self.auth_token_version,
            'email_verified': bool(self.email_verified),
            'email_verified_at': self.email_verified_at.isoformat() if self.email_verified_at else None,
            'email_verification_sent_at': self.email_verification_sent_at.isoformat() if self.email_verification_sent_at else None,
            'password_reset_requested_at': self.password_reset_requested_at.isoformat() if self.password_reset_requested_at else None,
            'password_reset_version': self.password_reset_version,
            'access_approval_status': self.access_approval_status,
            'access_approved_at': self.access_approved_at.isoformat() if self.access_approved_at else None,
            'access_reviewed_by_user_id': self.access_reviewed_by_user_id,
            'deactivated_at': self.deactivated_at.isoformat() if self.deactivated_at else None,
            'deactivated_by_user_id': self.deactivated_by_user_id,
            'deactivation_reason': self.deactivation_reason,
            'recovery_expires_at': self.recovery_expires_at.isoformat() if self.recovery_expires_at else None,
            'referral_code': self.referral_code,
            'referrals_earned': self.referrals_earned,
            'feedback_earned': self.feedback_earned,
            'referred_by_user_id': self.referred_by_user_id,
            'signup_referral_code_used': self.signup_referral_code_used,
            'ui_preferences': self.ui_preferences if isinstance(self.ui_preferences, dict) else {},
            'stripe_customer_id': self.stripe_customer_id,
            'stripe_subscription_id': self.stripe_subscription_id,
            'subscription_status': self.subscription_status,
            'active_organization_id': self.active_organization_id,
            'created_at': self.created_at.isoformat(),
            'updated_at': self.updated_at.isoformat(),
        }


class Organization(db.Model):
    __tablename__ = 'organizations'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    name = db.Column(db.String(255), nullable=False)
    slug = db.Column(db.String(255), unique=True, nullable=True)
    owner_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    plan_key = db.Column(
        db.String(50),
        nullable=False,
        default='team',
        index=True,
    )
    max_admin_seats = db.Column(
        db.Integer,
        nullable=False,
        default=2,
    )
    max_total_paid_seats = db.Column(
        db.Integer,
        nullable=True,
        default=None,
    )
    max_creator_seats = db.Column(
        db.Integer,
        nullable=False,
        default=5,
    )
    max_collaborator_seats = db.Column(
        db.Integer,
        nullable=False,
        default=10,
    )
    seat_policy_overrides = db.Column(
        db.JSON,
        nullable=True,
    )
    settings = db.Column(
        db.JSON,
        nullable=True,
        default=dict,
    )
    workos_organization_id = db.Column(db.String(255), nullable=True, unique=True, index=True)
    sso_status = db.Column(db.String(32), nullable=False, default='off', server_default='off', index=True)
    sso_enforced = db.Column(db.Boolean, nullable=False, default=False, server_default='false')
    sso_enforced_at = db.Column(db.DateTime, nullable=True)
    sso_grace_until = db.Column(db.DateTime, nullable=True)
    sso_mfa_attested_by = db.Column(db.String(36), db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    sso_mfa_attested_at = db.Column(db.DateTime, nullable=True)
    sso_recovery_admin_user_id = db.Column(db.String(36), db.ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    # Sessions for this org issued before this moment are refused (admin "sign everyone out").
    sso_sessions_revoked_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )
    members = db.relationship('OrganizationMember', backref='organization', lazy='dynamic')
    billing_account = db.relationship(
        'BillingAccount',
        back_populates='organization',
        uselist=False,
    )

    @property
    def owner_id(self):
        return self.owner_user_id

    @owner_id.setter
    def owner_id(self, value):
        self.owner_user_id = value

    @property
    def plan(self):
        return self.plan_key

    @plan.setter
    def plan(self, value):
        self.plan_key = value

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'slug': self.slug,
            'owner_id': self.owner_user_id,
            'plan': self.plan_key,
            'owner_user_id': self.owner_user_id,
            'plan_key': self.plan_key,
            'max_admin_seats': self.max_admin_seats,
            'max_total_paid_seats': self.max_total_paid_seats,
            'max_creator_seats': self.max_creator_seats,
            'max_collaborator_seats': self.max_collaborator_seats,
            'seat_policy_overrides': self.seat_policy_overrides if isinstance(self.seat_policy_overrides, dict) else {},
            'settings': self.settings if isinstance(self.settings, dict) else {},
            'sso_status': self.sso_status or 'off',
            'sso_enforced': bool(self.sso_enforced),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class BillingAccount(db.Model):
    """Organization-owned billing identity; never selected from UI context."""

    __tablename__ = 'billing_accounts'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'organizations.id',
            name='fk_billing_accounts_organization_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    status = db.Column(
        db.String(24),
        nullable=False,
        default='proposed',
        server_default='proposed',
    )
    currency = db.Column(db.String(3), nullable=False)
    account_anchor_at = db.Column(db.DateTime(timezone=True), nullable=False)
    processor = db.Column(db.String(32), nullable=True)
    processor_customer_id = db.Column(db.String(255), nullable=True)
    tax_context_json = db.Column(db.JSON, nullable=True)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=db.func.now(),
    )
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        server_default=db.func.now(),
    )

    organization = db.relationship('Organization', back_populates='billing_account')

    __table_args__ = (
        db.UniqueConstraint(
            'organization_id',
            name='uq_billing_accounts_organization_id',
        ),
        db.CheckConstraint(
            "status IN ('proposed', 'active', 'restricted', 'closed')",
            name='ck_billing_accounts_status',
        ),
        db.CheckConstraint(
            "length(currency) = 3 AND currency = lower(currency) AND "
            "substr(currency, 1, 1) BETWEEN 'a' AND 'z' AND "
            "substr(currency, 2, 1) BETWEEN 'a' AND 'z' AND "
            "substr(currency, 3, 1) BETWEEN 'a' AND 'z'",
            name='ck_billing_accounts_currency',
        ),
        db.CheckConstraint(
            '((processor IS NULL AND processor_customer_id IS NULL) OR '
            '(processor IS NOT NULL AND processor_customer_id IS NOT NULL))',
            name='ck_billing_accounts_processor_identity',
        ),
        db.Index(
            'uq_billing_accounts_processor_customer',
            'processor',
            'processor_customer_id',
            unique=True,
            postgresql_where=db.text('processor_customer_id IS NOT NULL'),
            sqlite_where=db.text('processor_customer_id IS NOT NULL'),
        ),
        db.Index(
            'ix_billing_accounts_status_created_at',
            'status',
            'created_at',
        ),
    )


class BillingRoleGrant(db.Model):
    """Billing permission independent of organization membership or plan."""

    __tablename__ = 'billing_role_grants'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    billing_account_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'billing_accounts.id',
            name='fk_billing_role_grants_billing_account_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'users.id',
            name='fk_billing_role_grants_user_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    role = db.Column(db.String(32), nullable=False)
    state = db.Column(
        db.String(16),
        nullable=False,
        default='active',
        server_default='active',
    )
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=True)
    granted_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'users.id',
            name='fk_billing_role_grants_granted_by_user_id',
            ondelete='SET NULL',
        ),
        nullable=True,
    )
    origin_type = db.Column(db.String(40), nullable=False)
    origin_id = db.Column(db.String(255), nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=db.func.now(),
    )

    billing_account = db.relationship('BillingAccount')
    user = db.relationship('User', foreign_keys=[user_id])
    granted_by_user = db.relationship('User', foreign_keys=[granted_by_user_id])

    __table_args__ = (
        db.UniqueConstraint(
            'billing_account_id',
            'user_id',
            'role',
            'starts_at',
            name='uq_billing_role_grants_account_user_role_start',
        ),
        db.CheckConstraint(
            "role IN ('billing_owner', 'billing_admin', 'billing_viewer')",
            name='ck_billing_role_grants_role',
        ),
        db.CheckConstraint(
            "state IN ('active', 'revoked', 'expired')",
            name='ck_billing_role_grants_state',
        ),
        db.CheckConstraint(
            'ends_at IS NULL OR ends_at > starts_at',
            name='ck_billing_role_grants_interval',
        ),
        db.Index(
            'uq_billing_role_grants_open_role',
            'billing_account_id',
            'user_id',
            'role',
            unique=True,
            postgresql_where=db.text("state = 'active' AND ends_at IS NULL"),
            sqlite_where=db.text("state = 'active' AND ends_at IS NULL"),
        ),
        db.Index(
            'ix_billing_role_grants_account_state',
            'billing_account_id',
            'state',
        ),
        db.Index(
            'ix_billing_role_grants_user_state',
            'user_id',
            'state',
        ),
    )


class IdempotencyRegistry(db.Model):
    """Durable claim identity for future billing command handlers."""

    __tablename__ = 'idempotency_registry'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    namespace = db.Column(db.String(64), nullable=False)
    key = db.Column(db.String(255), nullable=False)
    request_fingerprint = db.Column(db.String(64), nullable=False)
    state = db.Column(db.String(24), nullable=False)
    result_type = db.Column(db.String(64), nullable=True)
    result_id = db.Column(db.String(255), nullable=True)
    claimed_at = db.Column(db.DateTime(timezone=True), nullable=False)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    last_error_code = db.Column(db.String(120), nullable=True)

    __table_args__ = (
        db.UniqueConstraint(
            'namespace',
            'key',
            name='uq_idempotency_registry_namespace_key',
        ),
        db.CheckConstraint(
            "state IN ('claimed', 'completed', 'failed_retryable', 'failed_final')",
            name='ck_idempotency_registry_state',
        ),
        db.CheckConstraint(
            'length(request_fingerprint) = 64 AND '
            'request_fingerprint = lower(request_fingerprint)',
            name='ck_idempotency_registry_fingerprint',
        ),
        db.CheckConstraint(
            '((result_type IS NULL AND result_id IS NULL) OR '
            '(result_type IS NOT NULL AND result_id IS NOT NULL))',
            name='ck_idempotency_registry_result_reference',
        ),
        db.CheckConstraint(
            'completed_at IS NULL OR completed_at >= claimed_at',
            name='ck_idempotency_registry_completion_time',
        ),
        db.CheckConstraint(
            "state != 'completed' OR completed_at IS NOT NULL",
            name='ck_idempotency_registry_completed_state',
        ),
        db.CheckConstraint(
            "completed_at IS NULL OR state = 'completed'",
            name='ck_idempotency_registry_completion_state',
        ),
        db.CheckConstraint(
            "state = 'completed' OR (result_type IS NULL AND result_id IS NULL)",
            name='ck_idempotency_registry_result_state',
        ),
        db.CheckConstraint(
            "state NOT IN ('failed_retryable', 'failed_final') OR "
            'last_error_code IS NOT NULL',
            name='ck_idempotency_registry_failure_error',
        ),
        db.Index(
            'ix_idempotency_registry_state_claimed_at',
            'state',
            'claimed_at',
        ),
        db.Index(
            'ix_idempotency_registry_result_reference',
            'result_type',
            'result_id',
            postgresql_where=db.text('result_id IS NOT NULL'),
            sqlite_where=db.text('result_id IS NOT NULL'),
        ),
    )


class PricingPolicyVersion(db.Model):
    """Inactive versioned pricing-policy metadata."""

    __tablename__ = 'pricing_policy_versions'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    version = db.Column(db.String(64), nullable=False)
    state = db.Column(db.String(20), nullable=False)
    effective_at = db.Column(db.DateTime(timezone=True), nullable=True)
    approved_at = db.Column(db.DateTime(timezone=True), nullable=True)
    announced_at = db.Column(db.DateTime(timezone=True), nullable=True)
    superseded_at = db.Column(db.DateTime(timezone=True), nullable=True)
    approved_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'users.id',
            name='fk_pricing_policy_versions_approved_by_user_id',
            ondelete='SET NULL',
        ),
        nullable=True,
    )
    supersedes_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'pricing_policy_versions.id',
            name='fk_pricing_policy_versions_supersedes_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    credit_conversion_version = db.Column(db.String(64), nullable=False)
    rounding_rule = db.Column(db.String(32), nullable=False)
    conversion_json = db.Column(db.JSON, nullable=False)
    customer_credit_impact = db.Column(db.Boolean, nullable=False)
    notice_required = db.Column(db.Boolean, nullable=False)
    notice_evidence_reference = db.Column(db.String(255), nullable=True)

    approved_by_user = db.relationship('User', foreign_keys=[approved_by_user_id])
    supersedes = db.relationship('PricingPolicyVersion', remote_side=[id])

    __table_args__ = (
        db.UniqueConstraint(
            'version',
            name='uq_pricing_policy_versions_version',
        ),
        db.CheckConstraint(
            "state IN ('draft', 'approved', 'announced', 'effective', 'superseded')",
            name='ck_pricing_policy_versions_state',
        ),
        db.CheckConstraint(
            "rounding_rule = 'ceil_whole_credit'",
            name='ck_pricing_policy_versions_rounding_rule',
        ),
        db.CheckConstraint(
            'supersedes_id IS NULL OR supersedes_id != id',
            name='ck_pricing_policy_versions_not_self_superseding',
        ),
        db.CheckConstraint(
            "state = 'draft' OR approved_at IS NOT NULL",
            name='ck_pricing_policy_versions_approval',
        ),
        db.CheckConstraint(
            "state != 'announced' OR announced_at IS NOT NULL",
            name='ck_pricing_policy_versions_announcement',
        ),
        db.CheckConstraint(
            "state NOT IN ('effective', 'superseded') OR effective_at IS NOT NULL",
            name='ck_pricing_policy_versions_effective_time',
        ),
        db.CheckConstraint(
            "state != 'superseded' OR superseded_at IS NOT NULL",
            name='ck_pricing_policy_versions_superseded_time',
        ),
        db.CheckConstraint(
            "superseded_at IS NULL OR state = 'superseded'",
            name='ck_pricing_policy_versions_superseded_state',
        ),
        db.CheckConstraint(
            "announced_at IS NULL OR state IN ('announced', 'effective', 'superseded')",
            name='ck_pricing_policy_versions_announced_state',
        ),
        db.CheckConstraint(
            "notice_evidence_reference IS NULL OR "
            "length(trim(notice_evidence_reference)) > 0",
            name='ck_pricing_policy_versions_notice_evidence_value',
        ),
        db.CheckConstraint(
            "state NOT IN ('effective', 'superseded') OR NOT customer_credit_impact OR "
            'notice_required',
            name='ck_pricing_policy_versions_customer_impact_notice',
        ),
        db.CheckConstraint(
            "state NOT IN ('effective', 'superseded') OR NOT notice_required OR "
            '(announced_at IS NOT NULL AND notice_evidence_reference IS NOT NULL '
            'AND announced_at < effective_at)',
            name='ck_pricing_policy_versions_notice_evidence',
        ),
        db.Index(
            'uq_pricing_policy_versions_single_effective',
            'state',
            unique=True,
            postgresql_where=db.text("state = 'effective'"),
            sqlite_where=db.text("state = 'effective'"),
        ),
        db.Index(
            'ix_pricing_policy_versions_state_effective_at',
            'state',
            'effective_at',
        ),
        db.Index(
            'ix_pricing_policy_versions_approved_by_user_id',
            'approved_by_user_id',
        ),
        db.Index(
            'ix_pricing_policy_versions_supersedes_id',
            'supersedes_id',
        ),
    )


class ProviderRateEntry(db.Model):
    """Exact provider/model rates belonging to an inactive pricing version."""

    __tablename__ = 'provider_rate_entries'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    pricing_policy_version_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'pricing_policy_versions.id',
            name='fk_provider_rate_entries_pricing_policy_version_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    provider = db.Column(db.String(32), nullable=False)
    model = db.Column(db.String(255), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    unit_basis = db.Column(db.String(32), nullable=False)
    input_rate = db.Column(db.Numeric(20, 10), nullable=False)
    output_rate = db.Column(db.Numeric(20, 10), nullable=False)
    cache_tool_rate_json = db.Column(db.JSON, nullable=True)
    source_reference = db.Column(db.String(255), nullable=False)
    source_observed_at = db.Column(db.DateTime(timezone=True), nullable=False)

    pricing_policy_version = db.relationship('PricingPolicyVersion')

    __table_args__ = (
        db.UniqueConstraint(
            'pricing_policy_version_id',
            'provider',
            'model',
            name='uq_provider_rate_entries_policy_provider_model',
        ),
        db.CheckConstraint(
            "length(trim(provider)) > 0 AND length(trim(model)) > 0",
            name='ck_provider_rate_entries_identity',
        ),
        db.CheckConstraint(
            "length(currency) = 3 AND currency = lower(currency) AND "
            "substr(currency, 1, 1) BETWEEN 'a' AND 'z' AND "
            "substr(currency, 2, 1) BETWEEN 'a' AND 'z' AND "
            "substr(currency, 3, 1) BETWEEN 'a' AND 'z'",
            name='ck_provider_rate_entries_currency',
        ),
        db.CheckConstraint(
            "unit_basis = 'per_1m_tokens'",
            name='ck_provider_rate_entries_unit_basis',
        ),
        db.CheckConstraint(
            'input_rate >= 0 AND output_rate >= 0',
            name='ck_provider_rate_entries_nonnegative_rates',
        ),
        db.CheckConstraint(
            'length(trim(source_reference)) > 0',
            name='ck_provider_rate_entries_source_reference',
        ),
    )


class CapacityPolicyVersion(db.Model):
    """Inactive versioned short-term capacity-policy metadata."""

    __tablename__ = 'capacity_policy_versions'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    version = db.Column(db.String(64), nullable=False)
    state = db.Column(db.String(20), nullable=False)
    effective_at = db.Column(db.DateTime(timezone=True), nullable=True)
    approved_at = db.Column(db.DateTime(timezone=True), nullable=True)
    approved_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'users.id',
            name='fk_capacity_policy_versions_approved_by_user_id',
            ondelete='SET NULL',
        ),
        nullable=True,
    )
    approval_evidence_reference = db.Column(db.String(255), nullable=True)
    superseded_at = db.Column(db.DateTime(timezone=True), nullable=True)
    supersedes_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'capacity_policy_versions.id',
            name='fk_capacity_policy_versions_supersedes_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    rules_json = db.Column(db.JSON, nullable=False)

    approved_by_user = db.relationship('User', foreign_keys=[approved_by_user_id])
    supersedes = db.relationship('CapacityPolicyVersion', remote_side=[id])

    __table_args__ = (
        db.UniqueConstraint(
            'version',
            name='uq_capacity_policy_versions_version',
        ),
        db.CheckConstraint(
            "state IN ('draft', 'approved', 'effective', 'superseded')",
            name='ck_capacity_policy_versions_state',
        ),
        db.CheckConstraint(
            'supersedes_id IS NULL OR supersedes_id != id',
            name='ck_capacity_policy_versions_not_self_superseding',
        ),
        db.CheckConstraint(
            "state = 'draft' OR "
            '(approved_at IS NOT NULL AND approval_evidence_reference IS NOT NULL)',
            name='ck_capacity_policy_versions_approval',
        ),
        db.CheckConstraint(
            "state NOT IN ('effective', 'superseded') OR effective_at IS NOT NULL",
            name='ck_capacity_policy_versions_effective_time',
        ),
        db.CheckConstraint(
            "state != 'superseded' OR superseded_at IS NOT NULL",
            name='ck_capacity_policy_versions_superseded_time',
        ),
        db.CheckConstraint(
            "superseded_at IS NULL OR state = 'superseded'",
            name='ck_capacity_policy_versions_superseded_state',
        ),
        db.Index(
            'uq_capacity_policy_versions_single_effective',
            'state',
            unique=True,
            postgresql_where=db.text("state = 'effective'"),
            sqlite_where=db.text("state = 'effective'"),
        ),
        db.Index(
            'ix_capacity_policy_versions_state_effective_at',
            'state',
            'effective_at',
        ),
        db.Index(
            'ix_capacity_policy_versions_approved_by_user_id',
            'approved_by_user_id',
        ),
        db.Index(
            'ix_capacity_policy_versions_supersedes_id',
            'supersedes_id',
        ),
    )


class CreditLot(db.Model):
    """Immutable organization-owned credit funding source."""

    __tablename__ = 'credit_lots'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    billing_account_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'billing_accounts.id',
            name='fk_credit_lots_billing_account_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    source_type = db.Column(db.String(40), nullable=False)
    source_id = db.Column(db.String(255), nullable=False)
    member_attribution_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'users.id',
            name='fk_credit_lots_member_attribution_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    eligibility_scope = db.Column(db.JSON, nullable=True)
    original_amount = db.Column(db.BigInteger, nullable=False)
    available_at = db.Column(db.DateTime(timezone=True), nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=True)
    origin_evidence_json = db.Column(db.JSON, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=db.func.now(),
    )

    __table_args__ = (
        db.UniqueConstraint(
            'billing_account_id',
            'source_type',
            'source_id',
            name='uq_credit_lots_account_source',
        ),
        db.CheckConstraint(
            "source_type IN ('free_recurring', 'subscription_recurring', "
            "'enterprise_recurring', 'credit_pack_purchase', 'promotional', "
            "'trial', 'comp', 'internal', 'legacy_unattributed')",
            name='ck_credit_lots_source_type',
        ),
        db.CheckConstraint(
            'original_amount > 0',
            name='ck_credit_lots_original_amount',
        ),
        db.CheckConstraint(
            'expires_at IS NULL OR expires_at > available_at',
            name='ck_credit_lots_expiry',
        ),
        db.Index(
            'ix_credit_lots_account_allocation_order',
            'billing_account_id',
            'expires_at',
            'source_type',
            'available_at',
            'id',
        ),
        db.Index(
            'ix_credit_lots_member_attribution_id',
            'member_attribution_id',
        ),
    )


class CreditReservation(db.Model):
    """Inactive operation-level reservation coordination metadata."""

    __tablename__ = 'credit_reservations'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    billing_account_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'billing_accounts.id',
            name='fk_credit_reservations_billing_account_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    operation_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'ai_operations.id',
            name='fk_credit_reservations_operation_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    pricing_policy_version_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'pricing_policy_versions.id',
            name='fk_credit_reservations_pricing_policy_version_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    capacity_policy_version_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'capacity_policy_versions.id',
            name='fk_credit_reservations_capacity_policy_version_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    idempotency_registry_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'idempotency_registry.id',
            name='fk_credit_reservations_idempotency_registry_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    requested_amount = db.Column(db.BigInteger, nullable=False)
    authorized_amount = db.Column(db.BigInteger, nullable=False)
    state = db.Column(db.String(24), nullable=False)
    request_fingerprint = db.Column(db.String(64), nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=db.func.now(),
    )
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    finalized_at = db.Column(db.DateTime(timezone=True), nullable=True)

    __table_args__ = (
        db.UniqueConstraint(
            'operation_id',
            name='uq_credit_reservations_operation_id',
        ),
        db.UniqueConstraint(
            'idempotency_registry_id',
            name='uq_credit_reservations_idempotency_registry_id',
        ),
        db.CheckConstraint(
            'requested_amount > 0 AND authorized_amount > 0 '
            'AND authorized_amount <= requested_amount',
            name='ck_credit_reservations_amounts',
        ),
        db.CheckConstraint(
            "state IN ('reserved', 'partially_settled', 'settled', 'released', "
            "'expired')",
            name='ck_credit_reservations_state',
        ),
        db.CheckConstraint(
            'length(request_fingerprint) = 64 AND '
            'request_fingerprint = lower(request_fingerprint)',
            name='ck_credit_reservations_fingerprint',
        ),
        db.CheckConstraint(
            'expires_at > created_at',
            name='ck_credit_reservations_expiry',
        ),
        db.CheckConstraint(
            "((state IN ('settled', 'released', 'expired') AND finalized_at IS NOT NULL) "
            "OR (state IN ('reserved', 'partially_settled') AND finalized_at IS NULL))",
            name='ck_credit_reservations_finalization',
        ),
        db.Index(
            'ix_credit_reservations_account_state_expiry',
            'billing_account_id',
            'state',
            'expires_at',
        ),
        db.Index(
            'ix_credit_reservations_pricing_policy_version_id',
            'pricing_policy_version_id',
        ),
        db.Index(
            'ix_credit_reservations_capacity_policy_version_id',
            'capacity_policy_version_id',
        ),
    )


class CreditLedgerEntry(db.Model):
    """Append-only signed credit movement with complete provenance."""

    __tablename__ = 'credit_ledger_entries'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    billing_account_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'billing_accounts.id',
            name='fk_credit_ledger_entries_billing_account_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    lot_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'credit_lots.id',
            name='fk_credit_ledger_entries_lot_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    entry_type = db.Column(db.String(32), nullable=False)
    available_delta = db.Column(db.BigInteger, nullable=False)
    held_delta = db.Column(db.BigInteger, nullable=False)
    reservation_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'credit_reservations.id',
            name='fk_credit_ledger_entries_reservation_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    operation_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'ai_operations.id',
            name='fk_credit_ledger_entries_operation_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    related_entry_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'credit_ledger_entries.id',
            name='fk_credit_ledger_entries_related_entry_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    idempotency_registry_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'idempotency_registry.id',
            name='fk_credit_ledger_entries_idempotency_registry_id',
            ondelete='RESTRICT',
        ),
        nullable=False,
    )
    effective_at = db.Column(db.DateTime(timezone=True), nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=db.func.now(),
    )
    actor_type = db.Column(db.String(40), nullable=False)
    actor_id = db.Column(db.String(255), nullable=False)
    reason_code = db.Column(db.String(120), nullable=False)
    evidence_json = db.Column(db.JSON, nullable=False)

    __table_args__ = (
        db.UniqueConstraint(
            'idempotency_registry_id',
            name='uq_credit_ledger_entries_idempotency_registry_id',
        ),
        db.CheckConstraint(
            "entry_type IN ('grant', 'reservation', 'settlement', 'release', "
            "'expiration', 'refund_reversal', 'dispute_hold', "
            "'dispute_reversal', 'recovery', 'admin_adjustment', "
            "'migration_opening')",
            name='ck_credit_ledger_entries_type',
        ),
        db.CheckConstraint(
            'available_delta != 0 OR held_delta != 0',
            name='ck_credit_ledger_entries_nonzero',
        ),
        db.CheckConstraint(
            "((entry_type IN ('grant', 'recovery', 'migration_opening') "
            "AND available_delta > 0 AND held_delta = 0) OR "
            "(entry_type IN ('reservation', 'dispute_hold') "
            "AND available_delta < 0 AND held_delta > 0 "
            "AND available_delta + held_delta = 0) OR "
            "(entry_type = 'release' AND available_delta > 0 AND held_delta < 0 "
            "AND available_delta + held_delta = 0) OR "
            "(entry_type IN ('settlement', 'dispute_reversal') "
            "AND available_delta = 0 AND held_delta < 0) OR "
            "(entry_type = 'expiration' AND available_delta <= 0 "
            "AND held_delta <= 0 AND (available_delta < 0 OR held_delta < 0)) OR "
            "(entry_type = 'refund_reversal' "
            "AND available_delta < 0 AND held_delta = 0) OR "
            "(entry_type = 'admin_adjustment' AND available_delta != 0 "
            "AND held_delta = 0))",
            name='ck_credit_ledger_entries_shape',
        ),
        db.CheckConstraint(
            "((entry_type IN ('reservation', 'settlement') "
            "AND reservation_id IS NOT NULL AND operation_id IS NOT NULL) OR "
            "(entry_type = 'release' AND ((reservation_id IS NOT NULL "
            "AND operation_id IS NOT NULL) OR (reservation_id IS NULL "
            "AND operation_id IS NULL))) OR "
            "(entry_type NOT IN ('reservation', 'settlement', 'release') "
            "AND reservation_id IS NULL AND operation_id IS NULL))",
            name='ck_credit_ledger_entries_operation_reference',
        ),
        db.CheckConstraint(
            "((entry_type IN ('settlement', 'release', 'refund_reversal', "
            "'dispute_reversal', 'recovery') AND related_entry_id IS NOT NULL) "
            "OR entry_type = 'expiration' "
            "OR (entry_type NOT IN ('settlement', 'release', 'expiration', "
            "'refund_reversal', 'dispute_reversal', 'recovery') "
            "AND related_entry_id IS NULL))",
            name='ck_credit_ledger_entries_related_reference',
        ),
        db.CheckConstraint(
            'related_entry_id IS NULL OR related_entry_id != id',
            name='ck_credit_ledger_entries_not_self_related',
        ),
        db.CheckConstraint(
            'length(trim(actor_type)) > 0 AND length(trim(actor_id)) > 0 '
            'AND length(trim(reason_code)) > 0',
            name='ck_credit_ledger_entries_provenance',
        ),
        db.Index(
            'ix_credit_ledger_entries_account_effective',
            'billing_account_id',
            'effective_at',
            'id',
        ),
        db.Index(
            'ix_credit_ledger_entries_lot_effective',
            'lot_id',
            'effective_at',
            'id',
        ),
        db.Index(
            'ix_credit_ledger_entries_reservation_id',
            'reservation_id',
        ),
        db.Index(
            'ix_credit_ledger_entries_operation_id',
            'operation_id',
        ),
        db.Index(
            'ix_credit_ledger_entries_related_entry_id',
            'related_entry_id',
        ),
        db.Index(
            'uq_credit_ledger_entries_lot_opening',
            'lot_id',
            unique=True,
            postgresql_where=db.text(
                "entry_type IN ('grant', 'migration_opening')"
            ),
            sqlite_where=db.text(
                "entry_type IN ('grant', 'migration_opening')"
            ),
        ),
    )


class AppSetting(db.Model):
    __tablename__ = 'app_settings'

    key = db.Column(db.String(100), primary_key=True)
    value = db.Column(db.JSON, nullable=False, default=dict)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    def to_dict(self):
        return {
            'key': self.key,
            'value': self.value if isinstance(self.value, dict) else {},
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class OrganizationMember(db.Model):
    __tablename__ = 'organization_members'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    role = db.Column(db.String(32), nullable=False, default='collaborator', index=True)
    status = db.Column(db.String(32), nullable=False, default='active', index=True)
    invited_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    joined_at = db.Column(db.DateTime, nullable=True)
    last_active_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )

    __table_args__ = (
        db.UniqueConstraint('organization_id', 'user_id', name='uq_org_members_organization_user'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'organization_id': self.organization_id,
            'user_id': self.user_id,
            'role': self.role,
            'status': self.status,
            'invited_by': self.invited_by_user_id,
            'invited_by_user_id': self.invited_by_user_id,
            'joined_at': self.joined_at.isoformat() if self.joined_at else None,
            'last_active_at': self.last_active_at.isoformat() if self.last_active_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class OrganizationInvitation(db.Model):
    __tablename__ = 'organization_invitations'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    email = db.Column(db.String(255), nullable=False, index=True)
    role = db.Column(db.String(32), nullable=False, default='collaborator')
    token = db.Column(db.String(128), nullable=False, unique=True, index=True, default=lambda: str(uuid.uuid4()))
    status = db.Column(db.String(32), nullable=False, default='pending', index=True)
    invited_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    accepted_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    expires_at = db.Column(db.DateTime, nullable=True, index=True)
    accepted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )

    def to_dict(self):
        return {
            'id': self.id,
            'organization_id': self.organization_id,
            'email': self.email,
            'role': self.role,
            'token': self.token,
            'status': self.status,
            'invited_by': self.invited_by_user_id,
            'invited_by_user_id': self.invited_by_user_id,
            'accepted_by_user_id': self.accepted_by_user_id,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'accepted_at': self.accepted_at.isoformat() if self.accepted_at else None,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


# Compatibility alias for refined naming.
Invitation = OrganizationInvitation


class UserSession(db.Model):
    __tablename__ = 'user_sessions'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    session_id = db.Column(db.String(255), nullable=False)
    name = db.Column(db.String(255), nullable=False, default='Jaspen Intake')
    document_type = db.Column(db.String(100), nullable=False, default='strategy')
    status = db.Column(db.String(50), nullable=False, default='in_progress')
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    created_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    visibility = db.Column(db.String(32), nullable=False, default='private', index=True)
    shared_with_user_ids = db.Column(db.JSON, nullable=True, default=list)
    payload = db.Column(db.JSON, nullable=False, default=dict)
    scenarios_json = db.Column(db.JSON, nullable=True, default=dict)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # --- Canonical organization ownership (Phase 1) -----------------------
    #
    # `organization_id` above is the CANONICAL OWNER of the work product.
    # `user_id` and `created_by_user_id` are ATTRIBUTION and must never be
    # read as ownership for a Team+ org -- see app/session_access.py.
    #
    # `revision` is the optimistic-concurrency token. It must be used instead
    # of `updated_at`, which is derived from the CLIENT-supplied `timestamp`
    # in _normalize_session_payload() and therefore cannot be trusted.
    # Rows start at 1; every accepted mutation increments by exactly 1.
    revision = db.Column(db.Integer, nullable=False, default=1, server_default='1')
    last_edited_by_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )

    # Soft delete: when the user clicks "Delete from my history" we set
    # archived_at + purge_after. The row stays in the table (so we can undo
    # within the grace window) but is hidden from history queries.
    #
    # These two columns are ORGANIZATION-LEVEL state: archiving schedules a
    # purge that destroys the canonical row for everyone. A member removing a
    # shared project from their own history must NOT reach them -- that adds
    # their id to `hidden_for_user_ids` instead, which is per-member view
    # state and never schedules a purge. See archive_user_session().
    archived_at = db.Column(db.DateTime, nullable=True, index=True)
    purge_after = db.Column(db.DateTime, nullable=True, index=True)
    hidden_for_user_ids = db.Column(db.JSON, nullable=True, default=list)

    __table_args__ = (
        # Retained deliberately. It is the personal-scope guard and it is what
        # makes the migration additive. Canonical (organization_id, session_id)
        # uniqueness is NOT enforced here: the `__user_memory__` sentinel gives
        # every member of an org a row with an identical session_id, so a unique
        # constraint would be unsatisfiable. Canonicity is resolved in
        # app/session_access.py (oldest created_at wins).
        db.UniqueConstraint('user_id', 'session_id', name='uq_user_sessions_user_id_session_id'),
        db.Index('ix_user_sessions_user_id_updated_at', 'user_id', 'updated_at'),
        db.Index('ix_user_sessions_user_archived', 'user_id', 'archived_at'),
        db.Index('ix_user_sessions_org_session', 'organization_id', 'session_id'),
    )


class UserAuthSession(db.Model):
    __tablename__ = 'user_auth_sessions'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    token_jti = db.Column(db.String(128), nullable=False, unique=True, index=True)
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    auth_method = db.Column(db.String(32), nullable=True, index=True)
    sso_organization_id = db.Column(db.String(36), nullable=True, index=True)
    authenticated_at = db.Column(db.DateTime, nullable=True)
    last_activity_at = db.Column(db.DateTime, nullable=True)
    issued_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    expires_at = db.Column(db.DateTime, nullable=True, index=True)
    revoked_at = db.Column(db.DateTime, nullable=True, index=True)
    ip_address = db.Column(db.String(128), nullable=True)
    user_agent = db.Column(db.String(512), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.Index('ix_user_auth_sessions_user_revoked', 'user_id', 'revoked_at'),
    )


class SsoIdentity(db.Model):
    __tablename__ = 'sso_identities'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.String(36), db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    organization_id = db.Column(db.String(36), db.ForeignKey('organizations.id', ondelete='CASCADE'), nullable=False, index=True)
    provider = db.Column(db.String(32), nullable=False, default='workos', server_default='workos')
    provider_identity_id = db.Column(db.String(255), nullable=False)
    connection_id = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    last_login_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.UniqueConstraint('organization_id', 'provider', 'provider_identity_id', name='uq_sso_identity_provider'),
        db.UniqueConstraint('organization_id', 'user_id', name='uq_sso_identity_org_user'),
    )


class SsoLoginState(db.Model):
    __tablename__ = 'sso_login_states'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    state_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    organization_id = db.Column(db.String(36), db.ForeignKey('organizations.id', ondelete='CASCADE'), nullable=False, index=True)
    next_path = db.Column(db.String(512), nullable=False, default='/new', server_default='/new')
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    used_at = db.Column(db.DateTime, nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class UserDataset(db.Model):
    __tablename__ = 'user_datasets'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    filename = db.Column(db.String(255), nullable=False)
    row_count = db.Column(db.Integer, nullable=False)
    column_names = db.Column(db.JSON, nullable=False)
    data_preview = db.Column(db.JSON, nullable=True)
    status = db.Column(db.String(50), nullable=False, default='ready')
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'filename': self.filename,
            'row_count': self.row_count,
            'column_names': self.column_names if isinstance(self.column_names, list) else [],
            'data_preview': self.data_preview if isinstance(self.data_preview, list) else [],
            'status': self.status,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class BatchIdeaUpload(db.Model):
    __tablename__ = 'batch_idea_uploads'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    filename = db.Column(db.String(255), nullable=False)
    ideas_json = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(32), nullable=False, default='uploaded', index=True)
    ranking_result_json = db.Column(db.Text, nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    @staticmethod
    def _load_json_blob(raw, fallback):
        if not raw:
            return fallback
        try:
            parsed = json.loads(raw)
        except Exception:
            return fallback
        return parsed

    def ideas(self):
        parsed = self._load_json_blob(self.ideas_json, [])
        return parsed if isinstance(parsed, list) else []

    def ranking_result(self):
        parsed = self._load_json_blob(self.ranking_result_json, {})
        return parsed if isinstance(parsed, dict) else {}

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'organization_id': self.organization_id,
            'filename': self.filename,
            'ideas': self.ideas(),
            'status': self.status,
            'ranking_result': self.ranking_result(),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class SavedStarter(db.Model):
    __tablename__ = 'saved_starters'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    objective = db.Column(db.String(100), nullable=True)
    lever_defaults = db.Column(db.JSON, nullable=True)
    scoring_weights = db.Column(db.JSON, nullable=True)
    intake_context = db.Column(db.JSON, nullable=True)
    is_shared = db.Column(db.Boolean, nullable=False, default=False, index=True)
    source_thread_id = db.Column(db.String(255), nullable=True, index=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'organization_id': self.organization_id,
            'name': self.name,
            'description': self.description,
            'objective': self.objective,
            'lever_defaults': self.lever_defaults if isinstance(self.lever_defaults, dict) else {},
            'scoring_weights': self.scoring_weights if isinstance(self.scoring_weights, dict) else {},
            'intake_context': self.intake_context if isinstance(self.intake_context, dict) else {},
            'is_shared': bool(self.is_shared),
            'source_thread_id': self.source_thread_id,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class ConnectorSyncLog(db.Model):
    __tablename__ = 'connector_sync_logs'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4())
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    connector_id = db.Column(db.String(100), nullable=False, index=True)
    thread_id = db.Column(db.String(255), nullable=True, index=True)
    action = db.Column(db.String(100), nullable=False)
    status = db.Column(db.String(50), nullable=False, default='success')
    items_synced = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.Text, nullable=True)
    sync_metadata = db.Column(db.JSON, nullable=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'connector_id': self.connector_id,
            'thread_id': self.thread_id,
            'action': self.action,
            'status': self.status,
            'items_synced': int(self.items_synced or 0),
            'error_message': self.error_message,
            'sync_metadata': self.sync_metadata if isinstance(self.sync_metadata, dict) else {},
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class AdminAuditEvent(db.Model):
    __tablename__ = 'admin_audit_events'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    timestamp = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )
    actor_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id'),
        nullable=True,
        index=True,
    )
    actor_email = db.Column(db.String(255), nullable=True)
    action = db.Column(db.String(100), nullable=False, index=True)
    target_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id'),
        nullable=True,
        index=True,
    )
    target_email = db.Column(db.String(255), nullable=True)
    details = db.Column(db.JSON, nullable=True)
    remote_addr = db.Column(db.String(45), nullable=True)
    user_agent = db.Column(db.String(512), nullable=True)

    def to_dict(self):
        return {
            'timestamp': self.timestamp.isoformat() if self.timestamp else None,
            'actor_user_id': self.actor_user_id,
            'actor_email': self.actor_email,
            'action': self.action,
            'target_user_id': self.target_user_id,
            'target_email': self.target_email,
            'details': self.details if isinstance(self.details, dict) else {},
            'remote_addr': self.remote_addr,
            'user_agent': self.user_agent,
        }


class UsageEvent(db.Model):
    __tablename__ = 'usage_events'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    thread_id = db.Column(db.String(255), nullable=True, index=True)
    evaluation_id = db.Column(db.String(36), nullable=True, index=True)
    plan_key = db.Column(db.String(32), nullable=True, index=True)
    model_type = db.Column(db.String(16), nullable=True, index=True)
    provider = db.Column(db.String(32), nullable=True)
    model = db.Column(db.String(255), nullable=True)
    input_tokens = db.Column(db.Integer, nullable=False, default=0)
    output_tokens = db.Column(db.Integer, nullable=False, default=0)
    total_tokens = db.Column(db.Integer, nullable=False, default=0)
    credits_charged = db.Column(db.Integer, nullable=False, default=0)
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    endpoint = db.Column(db.String(120), nullable=True, index=True)
    operation_type = db.Column(db.String(80), nullable=True, index=True)
    raw_provider_cost_usd = db.Column(db.Numeric(14, 8), nullable=True)
    reserved_credits = db.Column(db.Integer, nullable=False, default=0)
    settled_credits = db.Column(db.Integer, nullable=False, default=0)
    success = db.Column(db.Boolean, nullable=False, default=True, index=True)
    error_code = db.Column(db.String(120), nullable=True)
    scorecard_id = db.Column(db.String(255), nullable=True, index=True)
    attachment_count = db.Column(db.Integer, nullable=False, default=0)
    extracted_attachment_tokens = db.Column(db.Integer, nullable=False, default=0)
    metadata_json = db.Column(db.JSON, nullable=True, default=dict)
    is_failover = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )

    __table_args__ = (
        db.Index('ix_usage_events_user_date', 'user_id', 'created_at'),
    )


class AIOperation(db.Model):
    """One customer-visible AI action and its single settlement boundary."""

    __tablename__ = 'ai_operations'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    billing_account_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'billing_accounts.id',
            name='fk_ai_operations_billing_account_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    pricing_policy_version_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'pricing_policy_versions.id',
            name='fk_ai_operations_pricing_policy_version_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    capacity_policy_version_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'capacity_policy_versions.id',
            name='fk_ai_operations_capacity_policy_version_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )
    thread_id = db.Column(db.String(255), nullable=True, index=True)
    operation_type = db.Column(db.String(80), nullable=False, index=True)
    idempotency_key = db.Column(db.String(255), nullable=True, unique=True)
    request_fingerprint = db.Column(db.String(64), nullable=True)
    status = db.Column(db.String(24), nullable=False, default='started', index=True)
    customer_visible = db.Column(db.Boolean, nullable=False, default=True)
    subsidized = db.Column(db.Boolean, nullable=False, default=False, index=True)
    subsidy_classification = db.Column(db.String(40), nullable=True, index=True)
    router_mode = db.Column(db.String(16), nullable=False, default='shadow')
    router_version = db.Column(db.String(64), nullable=False)
    route_class = db.Column(db.String(48), nullable=True, index=True)
    routing_reasons = db.Column(db.JSON, nullable=True, default=list)
    legacy_provider = db.Column(db.String(32), nullable=True)
    legacy_model = db.Column(db.String(255), nullable=True)
    selected_provider = db.Column(db.String(32), nullable=True)
    selected_model = db.Column(db.String(255), nullable=True)
    final_provider = db.Column(db.String(32), nullable=True)
    final_model = db.Column(db.String(255), nullable=True)
    escalated = db.Column(db.Boolean, nullable=False, default=False)
    policy_mode = db.Column(db.String(16), nullable=False, default='shadow')
    policy_version = db.Column(db.String(64), nullable=False)
    successful_provider_cost_usd = db.Column(db.Numeric(14, 8), nullable=True)
    total_provider_cost_usd = db.Column(db.Numeric(14, 8), nullable=True)
    projected_credits = db.Column(db.BigInteger, nullable=False, default=0)
    charged_credits = db.Column(db.BigInteger, nullable=False, default=0)
    settled_at = db.Column(db.DateTime, nullable=True)
    error_code = db.Column(db.String(120), nullable=True)
    result_json = db.Column(db.JSON, nullable=True)
    metadata_json = db.Column(db.JSON, nullable=True, default=dict)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    __table_args__ = (
        db.Index('ix_ai_operations_user_created', 'user_id', 'created_at'),
        db.Index('ix_ai_operations_billing_account_id', 'billing_account_id'),
        db.Index(
            'ix_ai_operations_pricing_policy_version_id',
            'pricing_policy_version_id',
        ),
        db.Index(
            'ix_ai_operations_capacity_policy_version_id',
            'capacity_policy_version_id',
        ),
    )


class AIProviderAttempt(db.Model):
    """Every provider attempt, including failures Jaspen absorbs."""

    __tablename__ = 'ai_provider_attempts'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    operation_id = db.Column(
        db.String(36),
        db.ForeignKey('ai_operations.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    sequence = db.Column(db.Integer, nullable=False)
    provider = db.Column(db.String(32), nullable=False)
    model = db.Column(db.String(255), nullable=True)
    outcome = db.Column(db.String(40), nullable=False)
    status_code = db.Column(db.Integer, nullable=True)
    duration_ms = db.Column(db.Integer, nullable=True)
    input_tokens = db.Column(db.Integer, nullable=False, default=0)
    output_tokens = db.Column(db.Integer, nullable=False, default=0)
    raw_provider_cost_usd = db.Column(db.Numeric(14, 8), nullable=True)
    customer_billable = db.Column(db.Boolean, nullable=False, default=False)
    error_code = db.Column(db.String(120), nullable=True)
    metadata_json = db.Column(db.JSON, nullable=True, default=dict)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    __table_args__ = (
        db.UniqueConstraint('operation_id', 'sequence', name='uq_ai_provider_attempt_operation_sequence'),
    )


class DecisionAssetEmail(db.Model):
    """Durable, idempotent delivery state for emailed decision artifacts."""

    __tablename__ = 'decision_asset_emails'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    thread_id = db.Column(db.String(255), nullable=False, index=True)
    evaluation_id = db.Column(db.String(36), nullable=True, index=True)
    scorecard_id = db.Column(db.String(255), nullable=True, index=True)
    recipient_email = db.Column(db.String(255), nullable=False)
    idempotency_key = db.Column(db.String(128), nullable=False)
    output_types = db.Column(db.JSON, nullable=False, default=list)
    status = db.Column(db.String(24), nullable=False, default='preparing', index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    error_category = db.Column(db.String(80), nullable=True)
    provider = db.Column(db.String(32), nullable=True)
    provider_response = db.Column(db.String(80), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )
    sent_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'idempotency_key', name='uq_decision_asset_email_user_key'),
        db.Index('ix_decision_asset_email_user_created', 'user_id', 'created_at'),
    )


class SharedArtifact(db.Model):
    """A frozen, read-only public copy of a scorecard or trade-off comparison.

    The snapshot is sanitized when the link is created; the public page only
    ever sees ``snapshot_json``, never the live thread.
    """

    __tablename__ = 'shared_artifacts'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    token = db.Column(db.String(64), nullable=False, unique=True, index=True)
    owner_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    thread_id = db.Column(db.String(255), nullable=False, index=True)
    artifact_type = db.Column(db.String(24), nullable=False)
    source_id = db.Column(db.String(255), nullable=True)
    title = db.Column(db.String(255), nullable=False, default='')
    snapshot_json = db.Column(db.JSON, nullable=False)
    include_evidence = db.Column(db.Boolean, nullable=False, default=False)
    disclosure_settings = db.Column(db.JSON, nullable=False, default=dict)
    disclosure_reviewed_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    revoked_by = db.Column(db.String(16), nullable=True)
    revoked_reason = db.Column(db.String(255), nullable=True)
    view_count = db.Column(db.Integer, nullable=False, default=0)
    last_viewed_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.Index('ix_shared_artifacts_owner_created', 'owner_user_id', 'created_at'),
    )


class DecisionShare(db.Model):
    """A customer-approved, frozen decision copy held for Jaspen staff."""

    __tablename__ = 'decision_shares'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    thread_id = db.Column(db.String(255), nullable=False, index=True)
    scorecard_id = db.Column(db.String(255), nullable=True)
    title = db.Column(db.String(255), nullable=True)
    snapshot_json = db.Column(db.JSON, nullable=True)
    snapshot_sha256 = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    withdrawn_at = db.Column(db.DateTime, nullable=True, index=True)

    __table_args__ = (
        db.Index('ix_decision_shares_org_created', 'organization_id', 'created_at'),
        db.Index('ix_decision_shares_user_created', 'user_id', 'created_at'),
    )


class SharedArtifactOwnership(db.Model):
    """Which organization owns a share link, decided from the underlying report.

    Kept beside ``shared_artifacts`` rather than as columns on it, so the
    original link rows are never rewritten. ``state`` is one of:
      personal      -- the report had no organization; the owner manages it.
      organization  -- the report belonged to ``organization_id``.
      ambiguous     -- the report was missing or matched several owners; the
                       link is held for review (disabled when enforcing).
    """

    __tablename__ = 'shared_artifact_ownership'

    shared_artifact_id = db.Column(
        db.String(36),
        db.ForeignKey('shared_artifacts.id', ondelete='CASCADE'),
        primary_key=True,
    )
    state = db.Column(db.String(16), nullable=False)
    organization_id = db.Column(db.String(36), nullable=True, index=True)
    source = db.Column(db.String(16), nullable=False, default='created')
    resolved_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    resolved_by_user_id = db.Column(db.String(36), nullable=True)
    note = db.Column(db.String(255), nullable=True)


class OrgAccessShadowEvent(db.Model):
    """An access the organization membership rule refused, or would refuse.

    Written while ORG_ACCESS_ENFORCEMENT is ``report`` (would refuse) or
    ``enforce`` (refused), for review before and after enforcement.
    """

    __tablename__ = 'org_access_shadow_events'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    mode = db.Column(db.String(16), nullable=False)
    path = db.Column(db.String(120), nullable=False, index=True)
    resource_type = db.Column(db.String(64), nullable=False)
    resource_id = db.Column(db.String(255), nullable=True)
    organization_id = db.Column(db.String(36), nullable=True, index=True)
    user_id = db.Column(db.String(36), nullable=True, index=True)
    reason = db.Column(db.String(64), nullable=False)


class AccountSharingControl(db.Model):
    """Admin kill switch for an account's public share links.

    Kept in its own table rather than as a column on ``users``: the production
    database role can create tables but does not own ``users``, so it cannot
    alter it.
    """

    __tablename__ = 'account_sharing_controls'

    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        primary_key=True,
    )
    sharing_disabled = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class SharedArtifactReport(db.Model):
    """A viewer's abuse report against a public share link."""

    __tablename__ = 'shared_artifact_reports'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    shared_artifact_id = db.Column(
        db.String(36),
        db.ForeignKey('shared_artifacts.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    reason = db.Column(db.String(40), nullable=False)
    details = db.Column(db.Text, nullable=True)
    reporter_fingerprint = db.Column(db.String(64), nullable=True)
    status = db.Column(db.String(24), nullable=False, default='open', index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


class StripeWebhookEvent(db.Model):
    __tablename__ = 'stripe_webhook_events'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    stripe_event_id = db.Column(db.String(255), nullable=False, unique=True, index=True)
    event_type = db.Column(db.String(100), nullable=False, index=True)
    processed = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        index=True,
    )
    processed_at = db.Column(db.DateTime, nullable=True, index=True)


class AdvisoryInquiry(db.Model):
    """An Executive Partnership Request from the Advisory Partnerships tab.

    Deliberately separate from EnterpriseInquiry: that model exists to capture
    a calculator estimate and requires participants, teams, usage, and a
    recommendation, none of which mean anything for a flat-fee advisory
    engagement. Nothing here is a commitment — engagements are still accepted
    on fit, capacity, timing, sponsorship, and decision readiness.
    """

    __tablename__ = 'advisory_inquiries'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    lead_id = db.Column(db.String(36), db.ForeignKey('leads.id', ondelete='CASCADE'), nullable=False, index=True)
    attribution_event_id = db.Column(
        db.Integer,
        db.ForeignKey('lead_attribution_events.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )

    # Which engagement they clicked; 'undecided' is a first-class answer.
    engagement = db.Column(db.String(40), nullable=False, index=True)
    phone = db.Column(db.String(40), nullable=True)

    decision_description = db.Column(db.Text, nullable=False)
    desired_outcome = db.Column(db.Text, nullable=False)
    # A band, never an exact figure — the question is meant to reveal how the
    # decision is being sized without asking for confidential financials.
    financial_impact_band = db.Column(db.String(40), nullable=True, index=True)
    decision_timeline = db.Column(db.String(40), nullable=False, index=True)
    participants_json = db.Column(db.Text, nullable=False, default='[]')
    decision_authority = db.Column(db.String(40), nullable=False)
    additional_notes = db.Column(db.Text, nullable=True)

    source_url = db.Column(db.String(1024), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)

    @property
    def participants(self):
        try:
            return json.loads(self.participants_json or '[]')
        except (TypeError, ValueError):
            return []

    def to_dict(self):
        return {
            'id': self.id,
            'lead_id': self.lead_id,
            'engagement': self.engagement,
            'phone': self.phone,
            'decision_description': self.decision_description,
            'desired_outcome': self.desired_outcome,
            'financial_impact_band': self.financial_impact_band,
            'decision_timeline': self.decision_timeline,
            'participants': self.participants,
            'decision_authority': self.decision_authority,
            'additional_notes': self.additional_notes,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class Payment(db.Model):
    """Money actually received, as reported by Stripe.

    One row per settled Stripe object. This table exists because plan
    membership is not evidence of payment: a plan set by coupon, by hand, or
    by an internal grant is indistinguishable from a paid one on the User
    row, which is how comped test accounts were once reported as revenue.

    Amounts are integer cents, mirroring Stripe exactly. Never floats.
    """

    __tablename__ = 'payments'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    organization_id = db.Column(db.String(36), nullable=True, index=True)
    billing_account_id = db.Column(
        db.String(36),
        db.ForeignKey(
            'billing_accounts.id',
            name='fk_payments_billing_account_id',
            ondelete='RESTRICT',
        ),
        nullable=True,
    )

    # The Stripe object id (in_… or pi_…). Unique, so a webhook retry or a
    # replayed event cannot double-count revenue.
    external_reference = db.Column(db.String(255), nullable=False, unique=True, index=True)
    # 'subscription_invoice' | 'limited_time_300k' | 'credit_pack'
    source = db.Column(db.String(40), nullable=False, index=True)

    # Net of discount — 0 for a fully-comped invoice.
    amount_paid_cents = db.Column(db.Integer, nullable=False, default=0)
    # List price before discount.
    amount_due_cents = db.Column(db.Integer, nullable=False, default=0)
    discount_cents = db.Column(db.Integer, nullable=False, default=0)
    currency = db.Column(db.String(8), nullable=False, default='usd')

    # True when the payment was fully discounted, so $0 redemptions can be
    # counted as redemptions instead of disappearing into a revenue average.
    is_comped = db.Column(db.Boolean, nullable=False, default=False, index=True)
    promotion_code = db.Column(db.String(120), nullable=True)

    plan_key = db.Column(db.String(40), nullable=True, index=True)
    # 'month' | 'year' | None for a one-time purchase.
    billing_interval = db.Column(db.String(10), nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True, index=True)
    paid_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.Index('ix_payments_paid_at_amount', 'paid_at', 'amount_paid_cents'),
        db.Index('ix_payments_billing_account_id', 'billing_account_id'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'external_reference': self.external_reference,
            'source': self.source,
            'amount_paid_cents': int(self.amount_paid_cents or 0),
            'amount_due_cents': int(self.amount_due_cents or 0),
            'discount_cents': int(self.discount_cents or 0),
            'currency': self.currency,
            'is_comped': bool(self.is_comped),
            'promotion_code': self.promotion_code,
            'plan_key': self.plan_key,
            'billing_interval': self.billing_interval,
            'paid_at': self.paid_at.isoformat() if self.paid_at else None,
        }


class AccountEntitlement(db.Model):
    """Permanent, auditable capabilities that are independent of plan state."""

    __tablename__ = 'account_entitlements'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    entitlement_key = db.Column(db.String(80), nullable=False, index=True)
    source = db.Column(db.String(80), nullable=False, default='system')
    external_reference = db.Column(db.String(255), nullable=True, unique=True, index=True)
    grant_metadata = db.Column(db.JSON, nullable=True, default=dict)
    granted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    revoked_at = db.Column(db.DateTime, nullable=True, index=True)
    revoke_reason = db.Column(db.String(255), nullable=True)

    __table_args__ = (
        db.UniqueConstraint('user_id', 'entitlement_key', name='uq_account_entitlements_user_key'),
    )


class PersistentCreditGrant(db.Model):
    """A non-expiring purchased/gifted balance, separate from monthly credits."""

    __tablename__ = 'persistent_credit_grants'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    entitlement_id = db.Column(
        db.String(36),
        db.ForeignKey('account_entitlements.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    source = db.Column(db.String(80), nullable=False, index=True)
    original_amount = db.Column(db.BigInteger, nullable=False)
    remaining_amount = db.Column(db.BigInteger, nullable=False)
    status = db.Column(db.String(32), nullable=False, default='active', index=True)
    external_reference = db.Column(db.String(255), nullable=False, unique=True, index=True)
    stripe_checkout_id = db.Column(db.String(255), nullable=True, index=True)
    stripe_invoice_id = db.Column(db.String(255), nullable=True, index=True)
    grant_metadata = db.Column(db.JSON, nullable=True, default=dict)
    granted_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    reversed_at = db.Column(db.DateTime, nullable=True)


class PersistentCreditTransaction(db.Model):
    """Append-only audit ledger for persistent credit changes."""

    __tablename__ = 'persistent_credit_transactions'

    id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    grant_id = db.Column(
        db.String(36),
        db.ForeignKey('persistent_credit_grants.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    transaction_type = db.Column(db.String(32), nullable=False, index=True)
    amount = db.Column(db.BigInteger, nullable=False)
    balance_after = db.Column(db.BigInteger, nullable=False)
    idempotency_key = db.Column(db.String(255), nullable=True, unique=True, index=True)
    usage_event_id = db.Column(
        db.Integer,
        db.ForeignKey('usage_events.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    transaction_metadata = db.Column(db.JSON, nullable=True, default=dict)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)


class Scorecard(db.Model):
    """Standalone peer scorecard. Creation order has no comparison meaning."""

    __tablename__ = 'scorecards'

    # Legacy scorecards can carry stable IDs with suffixes such as ``__edited``.
    # Keep those identifiers intact so migrated links and selections still resolve.
    id = db.Column(db.String(255), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    thread_id = db.Column(db.String(255), nullable=False, index=True)
    session_id = db.Column(db.String(255), nullable=True, index=True)
    evaluation_id = db.Column(db.String(36), nullable=True, index=True)
    decision_record_id = db.Column(
        db.String(36),
        db.ForeignKey('decision_records.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    project_name = db.Column(db.String(255), nullable=False, index=True)
    rubric = db.Column(db.JSON, nullable=True, default=dict)
    evidence = db.Column(db.JSON, nullable=True, default=list)
    score = db.Column(db.Numeric(8, 3), nullable=True, index=True)
    assumptions = db.Column(db.JSON, nullable=True, default=list)
    recommendation = db.Column(db.JSON, nullable=True)
    execution_plan_ref = db.Column(db.String(255), nullable=True, index=True)
    decision_fingerprint = db.Column(db.String(64), nullable=True, index=True)
    decision_state_reusable = db.Column(
        db.Boolean, nullable=False, default=False, server_default=db.false(), index=True,
    )
    reused_from_scorecard_id = db.Column(db.String(255), nullable=True, index=True)
    reuse_root_scorecard_id = db.Column(db.String(255), nullable=True, index=True)
    data = db.Column(db.JSON, nullable=False, default=dict)
    search_metadata = db.Column(db.JSON, nullable=True, default=dict)
    source = db.Column(db.String(40), nullable=False, default='native', index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    archived_at = db.Column(db.DateTime, nullable=True, index=True)

    __table_args__ = (
        db.Index('ix_scorecards_user_thread_created', 'user_id', 'thread_id', 'created_at'),
        db.Index(
            'ix_scorecards_org_reuse_lookup',
            'organization_id', 'decision_fingerprint', 'decision_state_reusable',
            'archived_at', 'updated_at',
        ),
        db.Index(
            'ix_scorecards_user_reuse_lookup',
            'user_id', 'decision_fingerprint', 'decision_state_reusable',
            'archived_at', 'updated_at',
        ),
    )

    def to_peer_dict(self):
        payload = dict(self.data) if isinstance(self.data, dict) else {}
        payload.update({
            'id': self.id,
            'analysis_id': self.id,
            'thread_id': self.thread_id,
            'evaluation_id': self.evaluation_id,
            'project_name': self.project_name,
            'name': payload.get('name') or self.project_name,
            'isBaseline': False,
            'is_baseline': False,
            'createdAt': payload.get('createdAt') or (self.created_at.isoformat() if self.created_at else None),
        })
        payload.pop('delta_vs_baseline', None)
        return payload


class OrgIdeaLedger(db.Model):
    """De-identified scoring signals retained per session for org-level
    benchmarking and pattern detection.

    The ledger is what survives a "Delete from my history" action: the
    original UserSession (with the idea text, chat, attachments) gets
    archived and eventually purged, but the structured signals here power
    the "ideas like this typically score X" experience for teams /
    enterprises. A "Purge permanently" action sets purged_at and nulls the
    user_id to fully anonymize the row.
    """
    __tablename__ = 'org_idea_ledger'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    ledger_id = db.Column(db.String(36), nullable=False, unique=True, default=lambda: str(uuid.uuid4()))
    organization_id = db.Column(
        db.String(36),
        db.ForeignKey('organizations.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    originating_user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='SET NULL'),
        nullable=True,
        index=True,
    )
    # While the UserSession still exists this links back to it; nulled when
    # the session is fully purged.
    source_session_id = db.Column(db.String(255), nullable=True, index=True)

    # High-level categorical tags — these stay even after purge.
    idea_category = db.Column(db.String(100), nullable=True, index=True)
    industry = db.Column(db.String(100), nullable=True, index=True)
    company_size = db.Column(db.String(50), nullable=True)

    # Scoring snapshot (structured numbers only — no free-text rationale).
    jaspen_score = db.Column(db.Integer, nullable=True, index=True)
    score_category = db.Column(db.String(20), nullable=True, index=True)
    dimensions = db.Column(db.JSON, nullable=True)       # {<dim>: {score, confidence, source}}
    risk_tags = db.Column(db.JSON, nullable=True)        # ["market_risk", "execution_risk", ...]
    recommendation_tags = db.Column(db.JSON, nullable=True)

    # Engagement signals — did the user actually use the workflow.
    had_tradeoff = db.Column(db.Boolean, nullable=False, default=False)
    had_execution_plan = db.Column(db.Boolean, nullable=False, default=False)
    phase_count = db.Column(db.Integer, nullable=True)
    task_count = db.Column(db.Integer, nullable=True)
    objective = db.Column(db.String(50), nullable=True)
    model_tier_used = db.Column(db.String(32), nullable=True)

    # Lifecycle: "active" | "archived" | "purged"
    outcome = db.Column(db.String(32), nullable=False, default='active', index=True)

    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    archived_at = db.Column(db.DateTime, nullable=True, index=True)
    purged_at = db.Column(db.DateTime, nullable=True, index=True)

    __table_args__ = (
        db.Index('ix_org_idea_ledger_org_score', 'organization_id', 'jaspen_score'),
        db.Index('ix_org_idea_ledger_industry_score', 'industry', 'jaspen_score'),
        db.Index('ix_org_idea_ledger_org_created', 'organization_id', 'created_at'),
    )


class SavedUtilityEstimate(db.Model):
    """A saved result from a public business utility (e.g. the Cost of Turnover
    calculator). Minimal and extensible: `utility_type` namespaces the utility,
    and the versioned JSON payloads let the utility evolve without a schema
    rewrite. Anonymous activity never creates a row here — a save only happens
    for an authenticated user.
    """

    __tablename__ = 'saved_utility_estimates'

    id = db.Column(
        db.String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    user_id = db.Column(
        db.String(36),
        db.ForeignKey('users.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    utility_type = db.Column(db.String(64), nullable=False, default='cost_of_turnover')
    source = db.Column(db.String(80), nullable=True)
    calculator_version = db.Column(db.String(32), nullable=True)
    benchmark_version = db.Column(db.String(32), nullable=True)

    # Versioned JSON payloads.
    user_inputs = db.Column(db.JSON, nullable=False, default=dict)
    defaults_used = db.Column(db.JSON, nullable=False, default=dict)
    result_breakdown = db.Column(db.JSON, nullable=False, default=list)
    built_using = db.Column(db.JSON, nullable=False, default=dict)

    total_low = db.Column(db.Integer, nullable=True)
    total_mid = db.Column(db.Integer, nullable=True)
    total_high = db.Column(db.Integer, nullable=True)

    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
    )

    __table_args__ = (
        db.Index('ix_saved_utility_estimates_user_utility', 'user_id', 'utility_type'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'utility_type': self.utility_type,
            'source': self.source,
            'calculator_version': self.calculator_version,
            'benchmark_version': self.benchmark_version,
            'user_inputs': self.user_inputs,
            'defaults_used': self.defaults_used,
            'result_breakdown': self.result_breakdown,
            'built_using': self.built_using,
            'total_low': self.total_low,
            'total_mid': self.total_mid,
            'total_high': self.total_high,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


# Phase 4 remains a separate inactive model component. Re-exporting the models
# keeps the repository's established ``app.models`` import surface without
# coupling any billing route, access gate, or legacy writer to the new tables.
from .models_billing_phase4 import (  # noqa: E402,F401
    BillingSubscription,
    CreditPeriod,
    EntitlementDefinition,
    EntitlementEvent,
    EntitlementInstance,
)
from .models_billing_phase5 import (  # noqa: E402,F401
    CommunicationOutbox,
    CommunicationOutboxAttempt,
    DomainEvent,
    ExternalEventInbox,
    ExternalEventInboxConflict,
    FinancialCase,
    FinancialCaseEvent,
    FinancialCaseEventLedgerEntry,
    FinancialCaseEventLine,
    FinancialCaseSourceFence,
    FinancialLine,
    FinancialTransaction,
)
from .models_billing_phase6 import RecurringCreditAllocation  # noqa: E402,F401
from .models_billing_phase7 import (  # noqa: E402,F401
    PlanChangeEvent,
    ScheduledPlanChange,
    UpgradeCreditAllocation,
)
from .models_billing_free_allowance import FreeAllowanceAdjustment  # noqa: E402,F401
from .models_billing_phase8 import (  # noqa: E402,F401
    SeatChange,
    SeatChangeEvent,
    SeatCommitment,
    SeatCommitmentFence,
    SeatFundingAttribution,
    SeatFundingUse,
    SeatTermFunding,
)
from .models_billing_phase9 import (  # noqa: E402,F401
    CreditPurchaseFunding,
    FinancialCaseCreditEffect,
    FinancialCaseLotEvaluation,
)
from .models_billing_phase10 import (  # noqa: E402,F401
    BillingStaffPermissionGrant,
    BillingStaffPermissionRevocation,
    CreditOfferFunding,
    CreditOfferRedemption,
)
from .models_billing_phase11 import (  # noqa: E402,F401
    EnterpriseContract,
    EnterpriseContractActivation,
    EnterpriseContractEvent,
    EnterpriseContractNotice,
    EnterpriseContractTermFunding,
    EnterpriseContractVersion,
)
from .models_billing_phase12 import (  # noqa: E402,F401
    AIAbsorbedUsage,
    AIBillingOperation,
    AICapacityDecision,
    AIOperationCheckpoint,
    AIProviderCallUsage,
)
from .models_billing_phase14 import (  # noqa: E402,F401
    BillingMigrationAccountResult,
    BillingMigrationOpening,
    BillingMigrationOperationDecision,
    BillingMigrationReview,
    BillingMigrationRun,
)
from .models_billing_identity import BillingModelAssignment  # noqa: E402,F401
from .models_billing_delivery import AIDeliveryJob, AIDeliveryStreamChunk, AIDeliveryWorkerState  # noqa: E402,F401
