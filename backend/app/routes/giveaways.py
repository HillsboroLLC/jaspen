"""Anonymous giveaway entry API. This blueprint never accepts product identity."""
import hashlib
import re
from ipaddress import ip_address
from uuid import uuid4

from cryptography.fernet import InvalidToken
from flask import Blueprint, current_app, jsonify, request
from sqlalchemy.exc import SQLAlchemyError

from app import db, limiter
from app.giveaway import (
    GiveawayError, email_key, encrypt, find_entry, identity_match_key, issue_verification, lock_campaign,
    public_status, require_settings, state, utcnow,
)
from app.giveaway_models import Giveaway, GiveawayEntry

giveaways_bp = Blueprint('giveaways', __name__)
US_JURISDICTIONS = frozenset(
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH '
    'NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'.split()
)
EMAIL = re.compile(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+")
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
ENTRY_FIELDS = {
    'name', 'email', 'residence', 'ageEligible', 'acceptRules', 'acknowledgePrivacy',
    'rulesVersion', 'privacyVersion', 'website',
}
ACCEPTED = {'message': 'If verification is available, check your inbox for a JASPEN giveaway email.'}


def client_bucket():
    remote = request.remote_addr or 'unknown'
    trusted = current_app.config.get('GIVEAWAY_TRUSTED_PROXY')
    if remote == trusted:
        try:
            return str(ip_address(request.headers.get('X-Real-IP', '')))
        except ValueError:
            pass
    return remote


def no_store(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


def handle_error(error):
    db.session.rollback()
    return jsonify({'error': str(error)}), error.status


def handle_storage_error(_error):
    db.session.rollback()
    current_app.logger.error('Giveaway storage or decryption failure.')
    return jsonify({'error': 'The giveaway service is temporarily unavailable.'}), 503


def json_body(fields):
    if request.content_length is None or request.content_length > 8192:
        raise GiveawayError('A bounded JSON request is required.', 413)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.keys() - fields:
        raise GiveawayError('Invalid request.')
    return data


def normalize_email(value):
    if not isinstance(value, str):
        raise GiveawayError('Enter a valid email address.')
    email = value.strip().lower()
    if len(email) > 254 or not EMAIL.fullmatch(email):
        raise GiveawayError('Enter a valid email address.')
    local, domain = email.split('@')
    if (
        len(local) > 64 or local.startswith('.') or local.endswith('.') or '..' in local
        or any(len(label) > 63 or label.startswith('-') or label.endswith('-') for label in domain.split('.'))
    ):
        raise GiveawayError('Enter a valid email address.')
    return email


giveaways_bp.after_request(no_store)
giveaways_bp.errorhandler(GiveawayError)(handle_error)
giveaways_bp.errorhandler(SQLAlchemyError)(handle_storage_error)
giveaways_bp.errorhandler(InvalidToken)(handle_storage_error)


def require_public_write():
    settings = require_settings()
    if request.headers.get('Origin') != settings[2]:
        raise GiveawayError('Request origin is not allowed.', 403)
    return settings


def require_open(slug):
    campaign = lock_campaign(slug)
    now = utcnow()
    if state(campaign, now) != 'OPEN':
        raise GiveawayError('Giveaway entries are closed.', 409)
    return campaign, now


@giveaways_bp.get('/<slug>')
@limiter.limit('60 per minute', key_func=client_bucket)
def status(slug):
    campaign = db.session.get(Giveaway, slug)
    if campaign is None:
        raise GiveawayError('Giveaway not found.', 404)
    result = public_status(campaign, utcnow())
    if result['status'] == 'OPEN':
        try:
            require_settings()
        except GiveawayError:
            result['status'] = 'COMING_SOON'
    return jsonify(result)


@giveaways_bp.post('/<slug>/entries')
@limiter.limit('15 per minute', key_func=client_bucket)
@limiter.shared_limit('300 per minute', scope='giveaway-submissions', key_func=lambda: 'all')
def enter(slug):
    cipher, key, _ = require_public_write()
    data = json_body(ENTRY_FIELDS)
    campaign, now = require_open(slug)
    if data.get('website'):
        campaign.suspicious_count += 1
        db.session.commit()
        return jsonify(ACCEPTED), 202

    name = data.get('name')
    residence = data.get('residence')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120 or any(ord(char) < 32 for char in name):
        raise GiveawayError('Enter your name.')
    if not isinstance(residence, str) or residence not in US_JURISDICTIONS or data.get('ageEligible') is not True:
        raise GiveawayError('Confirm your age eligibility and select an eligible state or jurisdiction.')
    if data.get('acceptRules') is not True or data.get('acknowledgePrivacy') is not True:
        raise GiveawayError('Accept the Official Rules and acknowledge the Giveaway Privacy Notice.')
    if data.get('rulesVersion') != campaign.rules_version or data.get('privacyVersion') != campaign.privacy_version:
        raise GiveawayError('The giveaway terms have changed. Refresh the page and review them.', 409)
    email = normalize_email(data.get('email'))
    entry = find_entry(campaign, email, key)
    if entry is None:
        entry = GiveawayEntry(
            id=str(uuid4()), giveaway_slug=slug, email_key=email_key(campaign, email, key), mail_count=0,
        )
        db.session.add(entry)
    else:
        campaign.duplicate_count += 1
    if issue_verification(entry, campaign, now, cipher):
        # The current token verifies the latest accepted submission. A complete
        # retry can recover a pending entry whose email was entered by another person.
        entry.identity_match_key = identity_match_key(campaign, name, residence, key)
        entry.identity_ciphertext = encrypt(cipher, {'name': name.strip(), 'email': email})
        entry.state_code = residence
        entry.accepted_rules_version = campaign.rules_version
        entry.acknowledged_privacy_version = campaign.privacy_version
        entry.entered_at = now
    db.session.commit()
    return jsonify(ACCEPTED), 202


@giveaways_bp.post('/<slug>/resend')
@limiter.limit('12 per minute', key_func=client_bucket)
@limiter.shared_limit('120 per minute', scope='giveaway-resends', key_func=lambda: 'all')
def resend(slug):
    cipher, key, _ = require_public_write()
    email = normalize_email(json_body({'email'}).get('email'))
    campaign, now = require_open(slug)
    entry = find_entry(campaign, email, key)
    if entry:
        issue_verification(entry, campaign, now, cipher)
        db.session.commit()
    return jsonify(ACCEPTED), 202


@giveaways_bp.post('/<slug>/verify')
@limiter.limit('24 per minute', key_func=client_bucket)
def verify(slug):
    require_public_write()
    token = json_body({'token'}).get('token')
    invalid = GiveawayError('This verification link is invalid, expired, or already used.', 400)
    if not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise invalid
    campaign, now = require_open(slug)
    digest = hashlib.sha256(token.encode('ascii')).hexdigest()
    entry = GiveawayEntry.query.filter_by(giveaway_slug=campaign.slug, token_hash=digest).first()
    if not entry or entry.verified_at or entry.excluded_at or now >= entry.token_expires_at:
        raise invalid
    entry.verified_at = now
    entry.token_hash = entry.token_expires_at = entry.delivery_ciphertext = None
    db.session.commit()
    return jsonify({'message': 'Your email is verified and your giveaway entry is confirmed.'})
