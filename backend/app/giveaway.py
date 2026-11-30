"""Server authority for an opt-in giveaway. Application timestamps are UTC."""
import base64
import hashlib
import hmac
import json
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from flask import current_app

from app import db
from app.email_provider import get_transactional_email_provider
from app.giveaway_models import Giveaway, GiveawayAudit, GiveawayDraw, GiveawayEntry

NEW_YORK = ZoneInfo('America/New_York')
ENTRY_DAYS = 14
DRAW_DAYS = 3
RESPONSE_DAYS = 7
PURGE_ELIGIBLE_DAYS = 89
TERMINAL_UNSUCCESSFUL = {'DECLINED', 'INELIGIBLE', 'NO_RESPONSE'}


class GiveawayError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def local_days_after(value, days):
    local = value.replace(tzinfo=timezone.utc).astimezone(NEW_YORK)
    return (local + timedelta(days=days)).astimezone(timezone.utc).replace(tzinfo=None)


def parse_timestamp(value):
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            raise ValueError
        return timestamp.astimezone(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError):
        raise GiveawayError('Provide timestamps with an explicit time zone.') from None


def state(giveaway, now):
    if not giveaway or giveaway.state == 'COMING_SOON':
        return 'COMING_SOON'
    if giveaway.state == 'CLOSED' or now >= giveaway.closes_at:
        return 'CLOSED'
    return 'OPEN' if giveaway.opens_at <= now else 'COMING_SOON'


def public_status(giveaway, now):
    status = state(giveaway, now)
    return {
        'status': status,
        'opensAt': iso(giveaway.opens_at) if giveaway else None,
        'closesAt': iso(giveaway.closes_at) if giveaway else None,
        'effectiveAt': iso(giveaway.effective_at) if giveaway else None,
        'disclosures': giveaway.disclosures if giveaway else None,
        'rulesVersion': giveaway.rules_version if giveaway else None,
        'privacyVersion': giveaway.privacy_version if giveaway else None,
        'prizeValueCents': giveaway.prize_value_cents if giveaway else None,
        'prizeItems': giveaway.prize_items if giveaway else None,
    }


def lock_campaign(slug):
    campaign = db.session.execute(
        db.select(Giveaway).where(Giveaway.slug == slug).with_for_update()
    ).scalar_one_or_none()
    if campaign is None:
        raise GiveawayError('Giveaway not found.', 404)
    return campaign


def get_cipher():
    key = current_app.config.get('GIVEAWAY_ENCRYPTION_KEY', '')
    try:
        return Fernet(key), base64.urlsafe_b64decode(key)
    except (TypeError, ValueError):
        raise GiveawayError('Giveaway registration is unavailable.', 503) from None


def require_settings():
    config = current_app.config
    cipher, key = get_cipher()
    origin = config.get('GIVEAWAY_FRONTEND_ORIGIN', '').rstrip('/')
    try:
        parts = urlsplit(origin)
        if parts.username or parts.password or parts.path or parts.query or parts.fragment:
            raise ValueError
        secure_origin = parts.scheme == 'https' and parts.hostname
        local_origin = parts.scheme == 'http' and parts.hostname in {'localhost', '127.0.0.1'}
        if not (secure_origin or (local_origin and config['TESTING'])):
            raise ValueError
    except (TypeError, ValueError):
        raise GiveawayError('Giveaway registration is unavailable.', 503) from None
    if not (config.get('GIVEAWAY_ENABLED') and config.get('GIVEAWAY_MAIL_ENABLED') and config.get('MAIL_DEFAULT_SENDER')):
        raise GiveawayError('Giveaway registration is unavailable.', 503)
    if not config['TESTING'] and (
        not (config.get('MAIL_USE_TLS') or config.get('MAIL_USE_SSL'))
        or config.get('MAIL_SERVER') in {None, '', 'smtp.example.com'}
    ):
        raise GiveawayError('Giveaway registration is unavailable.', 503)
    return cipher, key, origin


def audit(campaign, actor, action, subject=None, **details):
    db.session.add(GiveawayAudit(
        id=str(uuid4()), giveaway_slug=campaign.slug, actor_id=str(actor),
        action=action, subject_id=subject, details=details or None, happened_at=utcnow(),
    ))


def keyed_match(campaign, purpose, value, key):
    message = f'giveaway:{purpose}:v1:{campaign.slug}:{value}'.encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def email_key(campaign, email, key):
    return keyed_match(campaign, 'email', email, key)


def identity_match_key(campaign, name, residence, key):
    normalized = ' '.join(unicodedata.normalize('NFKC', name).casefold().split())
    return keyed_match(campaign, 'identity', f'{residence}:{normalized}', key)


def encrypt(cipher, payload):
    return cipher.encrypt(json.dumps(payload, ensure_ascii=False).encode('utf-8'))


def decrypt(cipher, payload):
    return json.loads(cipher.decrypt(payload))


def issue_verification(entry, campaign, now, cipher):
    if entry.verified_at or entry.excluded_at:
        return None
    if entry.mail_sent_at and now < entry.mail_sent_at + timedelta(minutes=2):
        return None
    if not entry.mail_window_at or now >= entry.mail_window_at + timedelta(days=1):
        entry.mail_window_at = now
        entry.mail_count = 0
    if entry.mail_count >= 5:
        return None
    token = secrets.token_urlsafe(32)
    entry.token_hash = hashlib.sha256(token.encode('ascii')).hexdigest()
    entry.token_expires_at = min(now + timedelta(hours=24), campaign.closes_at)
    entry.mail_sent_at = now
    entry.mail_count += 1
    entry.delivery_ciphertext = encrypt(cipher, {'token': token})
    return True


def send_verification(campaign_slug, email, token, origin):
    # The fragment stays out of HTTP logs, intermediaries and referrers.
    link = f'{origin}/youtube/giveaway/verify#token={token}'
    try:
        get_transactional_email_provider().send(
            subject='Verify your JASPEN giveaway entry',
            recipient=email,
            text_body=(
                f'Confirm your entry: {link}\n\n'
                'This link may be used once and expires after 24 hours or when entries close, whichever comes first. '
                'If you did not request this entry, you can ignore this email.'
            ),
            html_body=None,
            reply_to='giveaways@jaspen.ai',
        )
    except Exception:
        # SMTP exceptions can contain the address, server credentials, or message.
        current_app.logger.warning('Giveaway verification delivery failed for campaign %s', campaign_slug)


def deliver_pending(slug, limit=50):
    cipher, _, origin = require_settings()
    for _ in range(limit):
        campaign = lock_campaign(slug)
        now = utcnow()
        is_open = state(campaign, now) == 'OPEN'
        expired = GiveawayEntry.query.filter(
            GiveawayEntry.giveaway_slug == slug,
            GiveawayEntry.token_hash.is_not(None),
        )
        if is_open:
            expired = expired.filter(GiveawayEntry.token_expires_at <= now)
        expired.update({
            GiveawayEntry.delivery_ciphertext: None,
            GiveawayEntry.token_hash: None,
            GiveawayEntry.token_expires_at: None,
        }, synchronize_session=False)
        if not is_open:
            db.session.commit()
            return
        entry = GiveawayEntry.query.filter(
            GiveawayEntry.giveaway_slug == slug,
            GiveawayEntry.delivery_ciphertext.is_not(None),
            GiveawayEntry.token_expires_at > now,
        ).order_by(GiveawayEntry.mail_sent_at).first()
        if entry is None:
            db.session.commit()
            return
        token = decrypt(cipher, entry.delivery_ciphertext)['token']
        email = decrypt(cipher, entry.identity_ciphertext)['email']
        entry.delivery_ciphertext = None
        db.session.commit()
        send_verification(slug, email, token, origin)


def find_entry(campaign, email, key):
    return GiveawayEntry.query.filter_by(giveaway_slug=campaign.slug, email_key=email_key(campaign, email, key)).first()


def eligible_pool(campaign, now, excluded_ids=()):
    query = db.select(GiveawayEntry.id).where(
        GiveawayEntry.giveaway_slug == campaign.slug,
        GiveawayEntry.verified_at.is_not(None),
        GiveawayEntry.verified_at < (campaign.closed_at or campaign.closes_at or now),
        GiveawayEntry.excluded_at.is_(None),
    )
    if excluded_ids:
        query = query.where(GiveawayEntry.id.not_in(excluded_ids))
    return list(db.session.scalars(query.order_by(GiveawayEntry.id)))


def draws(campaign):
    return GiveawayDraw.query.filter_by(giveaway_slug=campaign.slug).order_by(GiveawayDraw.sequence).all()


def latest_draw(campaign):
    return GiveawayDraw.query.filter_by(giveaway_slug=campaign.slug).order_by(GiveawayDraw.sequence.desc()).first()


def select_winner(campaign, actor, now):
    if state(campaign, now) != 'CLOSED':
        raise GiveawayError('Close the giveaway before drawing.', 409)
    previous = draws(campaign)
    closed_at = campaign.closed_at or campaign.closes_at
    if not previous and now > local_days_after(closed_at, DRAW_DAYS):
        raise GiveawayError('The drawing deadline has passed. Refer this giveaway for legal review.', 409)
    if previous and previous[-1].status not in TERMINAL_UNSUCCESSFUL:
        raise GiveawayError('Resolve the current selection before drawing an alternate.', 409)
    pool = eligible_pool(campaign, now, [draw.selected_entry_id for draw in previous])
    if not pool:
        raise GiveawayError('There are no remaining eligible entries.', 409)
    index = secrets.randbelow(len(pool))
    draw = GiveawayDraw(
        id=str(uuid4()), giveaway_slug=campaign.slug, sequence=len(previous) + 1,
        selected_entry_id=pool[index], pool=pool, pool_size=len(pool),
        pool_digest=hashlib.sha256('\n'.join(pool).encode('ascii')).hexdigest(), chosen_index=index,
        status='SELECTED', drawn_at=now,
    )
    db.session.add(draw)
    audit(campaign, actor, 'draw', draw.id, sequence=draw.sequence, pool_size=len(pool), algorithm='secrets.randbelow')
    return draw


def purge_unsuccessful(campaign, actor, now):
    closed_at = campaign.closed_at or campaign.closes_at
    if state(campaign, now) != 'CLOSED' or now < local_days_after(closed_at, PURGE_ELIGIBLE_DAYS):
        raise GiveawayError('The unsuccessful-entry retention deadline has not arrived.', 409)
    if campaign.operational_hold:
        raise GiveawayError('A campaign legal hold is active.', 409)
    latest = latest_draw(campaign)
    query = GiveawayEntry.query.filter_by(giveaway_slug=campaign.slug, legal_hold=False)
    if latest and latest.status not in TERMINAL_UNSUCCESSFUL:
        query = query.filter(GiveawayEntry.id != latest.selected_entry_id)
    deleted = query.delete(synchronize_session=False)
    saved_pools = [draw for draw in draws(campaign) if draw.pool]
    for draw in saved_pools:
        draw.pool = []
    if deleted or saved_pools:
        audit(campaign, actor, 'purge_unsuccessful', deleted=deleted)
    return deleted
