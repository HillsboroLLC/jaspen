"""JWT-protected giveaway operations. No public administrator interface."""
import re

from cryptography.fernet import InvalidToken
from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import get_jwt_identity, get_jwt_request_location, jwt_required
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError

from app import db, limiter
from app.admin_policy import is_global_admin
from app.giveaway import (
    ENTRY_DAYS, RESPONSE_DAYS, TERMINAL_UNSUCCESSFUL, GiveawayError,
    audit, decrypt, eligible_pool, encrypt, find_entry, get_cipher, iso, latest_draw, local_days_after,
    lock_campaign, parse_timestamp, public_status, purge_unsuccessful, require_settings,
    select_winner, state, utcnow,
)
from app.giveaway_models import GiveawayEntry
from app.models import User
from app.routes.giveaways import US_JURISDICTIONS, handle_error, handle_storage_error, json_body, no_store, normalize_email

giveaway_admin_bp = Blueprint('giveaway_admin', __name__)
giveaway_admin_bp.after_request(no_store)
giveaway_admin_bp.errorhandler(GiveawayError)(handle_error)
giveaway_admin_bp.errorhandler(SQLAlchemyError)(handle_storage_error)
giveaway_admin_bp.errorhandler(InvalidToken)(handle_storage_error)
VERSION = re.compile(r'[A-Za-z0-9._-]{1,80}')
OPEN_APPROVALS = {'milestoneReached', 'rulesApproved', 'privacyApproved', 'entrySystemTested', 'prizesPublished', 'sponsorAddressApproved'}
OPEN_FIELDS = OPEN_APPROVALS | {
    'opensAt', 'closesAt', 'effectiveAt', 'rulesVersion', 'privacyVersion', 'prizeValueCents',
    'prizeItems', 'serviceProviders', 'backupRetention', 'sponsorApprovalReference',
}
ADDRESS_FIELDS = {'line1', 'line2', 'city', 'state', 'postalCode'}


def admin_actor():
    if get_jwt_request_location() == 'cookies' and not current_app.config['JWT_COOKIE_CSRF_PROTECT']:
        raise GiveawayError('CSRF protection is required for administrator access.', 403)
    user = db.session.get(User, str(get_jwt_identity()))
    if not user or not is_global_admin(user, app_config=current_app.config):
        raise GiveawayError('Admin access required.', 403)
    return user.id


def bounded_text(value, maximum):
    return isinstance(value, str) and 1 <= len(value.strip()) <= maximum and not any(ord(char) < 32 for char in value)


def open_campaign(campaign, actor, now, data):
    require_settings()
    if campaign.state != 'COMING_SOON' or not OPEN_APPROVALS <= data.keys() or any(data[key] is not True for key in OPEN_APPROVALS):
        raise GiveawayError('Explicit opening and all campaign approvals are required.', 409)
    approval_ref = data.get('sponsorApprovalReference')
    if not isinstance(approval_ref, str) or not VERSION.fullmatch(approval_ref):
        raise GiveawayError('Supply the sponsor’s explicit opening approval reference.')
    opens_at = parse_timestamp(data.get('opensAt'))
    closes_at = parse_timestamp(data.get('closesAt'))
    if opens_at < now or closes_at != local_days_after(opens_at, ENTRY_DAYS):
        raise GiveawayError('Set a future opening and a closing 14 New York calendar days later.')
    effective_at = parse_timestamp(data.get('effectiveAt'))
    if effective_at > opens_at:
        raise GiveawayError('The rules must take effect by the time entries open.')
    if not all(bounded_text(data.get(field), 1000) for field in ('serviceProviders', 'backupRetention')):
        raise GiveawayError('Supply approved service-provider and backup-retention disclosures.')
    versions = [data.get('rulesVersion'), data.get('privacyVersion')]
    if any(not isinstance(version, str) or not VERSION.fullmatch(version) for version in versions):
        raise GiveawayError('Supply approved policy version identifiers.')
    value, items = data.get('prizeValueCents'), data.get('prizeItems')
    if type(value) is not int or not 0 < value <= 2147483647:
        raise GiveawayError('Supply the approved prize value in cents.')
    if not isinstance(items, list) or not 1 <= len(items) <= 20 or any(
        not isinstance(item, dict) or item.keys() != {'name', 'description'}
        or not bounded_text(item['name'], 120) or not bounded_text(item['description'], 500)
        for item in items
    ):
        raise GiveawayError('Supply the approved prize descriptions.')

    campaign.state = 'OPEN'
    campaign.opens_at, campaign.closes_at = opens_at, closes_at
    campaign.effective_at = effective_at
    campaign.disclosures = {'serviceProviders': data['serviceProviders'], 'backupRetention': data['backupRetention']}
    campaign.rules_version, campaign.privacy_version = versions
    campaign.prize_value_cents = value
    campaign.prize_items = items
    audit(campaign, actor, 'authorize_open', opens_at=iso(opens_at), closes_at=iso(closes_at),
          rules_version=versions[0], privacy_version=versions[1], prize_value_cents=value,
          sponsor_approval_reference=approval_ref)


def draw_summary(draw):
    if not draw:
        return None
    deadline = local_days_after(draw.notified_at, RESPONSE_DAYS) if draw.notified_at else None
    return {
        'id': draw.id, 'selection': draw.sequence, 'entryId': draw.selected_entry_id, 'status': draw.status,
        'poolSize': draw.pool_size, 'drawnAt': iso(draw.drawn_at), 'responseDeadline': iso(deadline),
        'addressReceivedAt': iso(draw.address_received_at),
        'fulfillmentTarget': iso(local_days_after(draw.address_received_at, 30)) if draw.address_received_at else None,
    }


@giveaway_admin_bp.get('/<slug>')
@jwt_required()
@limiter.limit('30 per minute')
def status(slug):
    admin_actor()
    campaign = lock_campaign(slug)
    now = utcnow()
    counts = db.session.query(func.count(GiveawayEntry.id), func.count(GiveawayEntry.verified_at)).filter_by(
        giveaway_slug=slug,
    ).one()
    return jsonify({
        **public_status(campaign, now), 'configuredState': campaign.state, 'closedAt': iso(campaign.closed_at),
        'entries': counts[0], 'verified': counts[1], 'duplicates': campaign.duplicate_count,
        'suspicious': campaign.suspicious_count, 'retentionHold': campaign.operational_hold,
        'latestDraw': draw_summary(latest_draw(campaign)),
    })


@giveaway_admin_bp.get('/<slug>/pool')
@jwt_required()
@limiter.limit('20 per minute')
def pool(slug):
    actor = admin_actor()
    campaign = lock_campaign(slug)
    now = utcnow()
    if state(campaign, now) != 'CLOSED':
        raise GiveawayError('The final pool is available after closing.', 409)
    offset = request.args.get('offset', 0, type=int)
    if offset < 0:
        raise GiveawayError('Invalid offset.')
    draw = latest_draw(campaign)
    ids = draw.pool if draw else eligible_pool(campaign, now)
    total = draw.pool_size if draw else len(ids)
    audit(campaign, actor, 'review_pool', draw.id if draw else None, offset=offset)
    db.session.commit()
    return jsonify({'total': total, 'entryIds': ids[offset:offset + 100], 'digest': draw.pool_digest if draw else None})


@giveaway_admin_bp.get('/<slug>/overlaps')
@jwt_required()
@limiter.limit('20 per minute')
def overlaps(slug):
    actor = admin_actor()
    campaign = lock_campaign(slug)
    now = utcnow()
    if state(campaign, now) != 'CLOSED':
        raise GiveawayError('Review eligible overlaps after closing.', 409)
    offset = request.args.get('offset', 0, type=int)
    if offset < 0:
        raise GiveawayError('Invalid offset.')
    key = GiveawayEntry.identity_match_key
    eligible = GiveawayEntry.query.filter(
        GiveawayEntry.giveaway_slug == slug,
        GiveawayEntry.verified_at.is_not(None),
        GiveawayEntry.excluded_at.is_(None),
        key.is_not(None),
    )
    grouped = eligible.with_entities(key).group_by(key).having(func.count() > 1)
    keys = [row[0] for row in grouped.order_by(key).offset(offset).limit(25)]
    groups = {match: [] for match in keys}
    for match, entry in eligible.with_entities(key, GiveawayEntry.id).filter(key.in_(keys)).order_by(GiveawayEntry.id):
        groups[match].append(entry)
    audit(campaign, actor, 'review_overlaps', offset=offset)
    db.session.commit()
    return jsonify({'groups': list(groups.values()), 'totalGroups': grouped.count()})


@giveaway_admin_bp.get('/<slug>/selection')
@jwt_required()
@limiter.limit('20 per minute')
def selection(slug):
    actor = admin_actor()
    campaign = lock_campaign(slug)
    draw = latest_draw(campaign)
    if not draw or draw.status in TERMINAL_UNSUCCESSFUL:
        raise GiveawayError('There is no current selection.', 404)
    entry = db.session.get(GiveawayEntry, draw.selected_entry_id)
    if not entry:
        raise GiveawayError('The selected entry’s personal information has been removed.', 410)
    cipher, _ = get_cipher()
    result = {**draw_summary(draw), **decrypt(cipher, entry.identity_ciphertext), 'residence': entry.state_code}
    if draw.shipping_ciphertext:
        result['shipping'] = decrypt(cipher, draw.shipping_ciphertext)
    audit(campaign, actor, 'review_selection', draw.id)
    db.session.commit()
    return jsonify(result)


def record_shipping(draw, data, now):
    if (
        not ADDRESS_FIELDS - {'line2'} <= data.keys()
        or any(not bounded_text(data.get(field), 120) for field in {'line1', 'city'})
        or (data.get('line2') and not bounded_text(data['line2'], 120))
        or not isinstance(data.get('state'), str) or data['state'] not in US_JURISDICTIONS
        or not isinstance(data.get('postalCode'), str) or not re.fullmatch(r'[0-9]{5}(?:-[0-9]{4})?', data['postalCode'])
    ):
        raise GiveawayError('Provide a valid eligible U.S. shipping address.')
    cipher, _ = get_cipher()
    draw.shipping_ciphertext = encrypt(cipher, {field: data[field].strip() for field in data if data[field]})
    draw.address_received_at = draw.address_received_at or now


DRAW_ACTIONS = {
    'authorize-notification': ({'SELECTED'}, 'NOTIFICATION_AUTHORIZED', set()),
    'record-notification': ({'NOTIFICATION_AUTHORIZED'}, 'NOTIFIED', {'sentAt'}),
    'record-response': ({'NOTIFIED'}, 'RESPONDED', {'receivedAt'}),
    'confirm-eligibility': ({'RESPONDED'}, 'ELIGIBLE', set()),
    'record-shipping': ({'ELIGIBLE'}, 'ELIGIBLE', ADDRESS_FIELDS),
    'record-fulfillment': ({'ELIGIBLE'}, 'FULFILLED', set()),
    'declined': ({'NOTIFIED', 'RESPONDED', 'ELIGIBLE'}, 'DECLINED', set()),
    'ineligible': ({'SELECTED', 'NOTIFICATION_AUTHORIZED', 'NOTIFIED', 'RESPONDED', 'ELIGIBLE'}, 'INELIGIBLE', set()),
    'no-response': ({'NOTIFIED'}, 'NO_RESPONSE', set()),
}


def update_draw(campaign, actor, now, action, data):
    valid_statuses, target_status, _ = DRAW_ACTIONS[action]
    draw = latest_draw(campaign)
    if not draw or data.get('drawId') != draw.id or draw.status not in valid_statuses:
        raise GiveawayError('The selection changed or does not allow this action.', 409)
    if action == 'record-notification':
        sent_at = parse_timestamp(data.get('sentAt'))
        if not draw.drawn_at <= sent_at <= now:
            raise GiveawayError('Supply the actual notification time.')
        draw.notified_at = sent_at
    elif action == 'record-response':
        received_at = parse_timestamp(data.get('receivedAt'))
        if not draw.notified_at <= received_at <= min(now, local_days_after(draw.notified_at, RESPONSE_DAYS)):
            raise GiveawayError('The response must be received within seven calendar days of notification.', 409)
    elif action == 'no-response':
        if now < local_days_after(draw.notified_at, RESPONSE_DAYS):
            raise GiveawayError('The response deadline has not passed.', 409)
    elif action == 'record-shipping':
        record_shipping(draw, {key: value for key, value in data.items() if key != 'drawId'}, now)
    elif action == 'record-fulfillment' and not draw.shipping_ciphertext:
        raise GiveawayError('Record the winner’s shipping information first.', 409)
    if target_status in TERMINAL_UNSUCCESSFUL or target_status == 'FULFILLED':
        draw.shipping_ciphertext = None
    draw.status = target_status
    details = {}
    if action == 'record-response':
        details['received_at'] = iso(received_at)
    if action == 'record-notification':
        details['sent_at'] = iso(draw.notified_at)
    audit(campaign, actor, action, draw.id, **details)
    return draw


@giveaway_admin_bp.post('/<slug>/actions/<action>')
@jwt_required()
@limiter.limit('20 per minute')
def campaign_action(slug, action):
    actor = admin_actor()
    campaign = lock_campaign(slug)
    now = utcnow()
    result = {}

    if action == 'open':
        open_campaign(campaign, actor, now, json_body(OPEN_FIELDS))
    elif action == 'close':
        json_body(set())
        if campaign.state != 'OPEN':
            raise GiveawayError('The giveaway must be authorized before it can be closed.', 409)
        campaign.state = 'CLOSED'
        campaign.closed_at = min(now, campaign.closes_at)
        audit(campaign, actor, 'close', closed_at=iso(campaign.closed_at))
    elif action == 'draw':
        data = json_body({'previousDrawId'})
        previous = latest_draw(campaign)
        if data.get('previousDrawId') != (previous.id if previous else None):
            raise GiveawayError('Review the current selection before drawing.', 409)
        result['selection'] = draw_summary(select_winner(campaign, actor, now))
    elif action in DRAW_ACTIONS:
        # Verify and validate the expected draw ID inside the locked transaction.
        data = json_body(DRAW_ACTIONS[action][2] | {'drawId'})
        result['selection'] = draw_summary(update_draw(campaign, actor, now, action, data))
    elif action == 'exclude-entry':
        data = json_body({'entryId', 'reason'})
        result = entry_privacy_action(campaign, actor, now, action, data)
    elif action in {'withdraw-entry', 'purge-winner', 'set-entry-hold'}:
        data = json_body({'email', 'hold'} if action == 'set-entry-hold' else {'email'} if action == 'withdraw-entry' else {'drawId'})
        result = entry_privacy_action(campaign, actor, now, action, data)
    elif action == 'retention-hold':
        hold = json_body({'hold'}).get('hold')
        if type(hold) is not bool:
            raise GiveawayError('Confirm the legal hold state.')
        campaign.operational_hold = hold
        audit(campaign, actor, 'retention_hold', hold=hold)
    elif action == 'purge-unsuccessful':
        json_body(set())
        result['deleted'] = purge_unsuccessful(campaign, actor, now)
    else:
        raise GiveawayError('Action not found.', 404)

    db.session.commit()
    return jsonify({**result, 'status': state(campaign, now)})


def entry_privacy_action(campaign, actor, now, action, data):
    selected = latest_draw(campaign)
    if action == 'purge-winner':
        if not selected or data.get('drawId') != selected.id or selected.status != 'FULFILLED':
            raise GiveawayError('Resolve prize fulfillment before deleting winner information.', 409)
        entry = db.session.get(GiveawayEntry, selected.selected_entry_id)
    elif action == 'exclude-entry':
        entry_id = data.get('entryId')
        entry = db.session.get(GiveawayEntry, entry_id) if isinstance(entry_id, str) else None
        if entry and entry.giveaway_slug != campaign.slug:
            entry = None
    else:
        _, key = get_cipher()
        entry = find_entry(campaign, normalize_email(data.get('email')), key)
    if not entry:
        raise GiveawayError('Entry not found.', 404)

    if action == 'set-entry-hold':
        if type(data.get('hold')) is not bool:
            raise GiveawayError('Confirm the legal hold state.')
        entry.legal_hold = data['hold']
        audit(campaign, actor, action, entry.id, hold=entry.legal_hold)
    elif action == 'exclude-entry':
        if selected and selected.selected_entry_id == entry.id:
            raise GiveawayError('Resolve this entry through the current selection workflow.', 409)
        reason = data.get('reason')
        if reason not in ('duplicate', 'ineligible', 'fraud', 'guidelines'):
            raise GiveawayError('Select an approved reason for exclusion.')
        entry.excluded_at = entry.excluded_at or now
        entry.token_hash = entry.token_expires_at = entry.delivery_ciphertext = None
        audit(campaign, actor, action, entry.id, reason=reason)
    else:
        if entry.legal_hold or campaign.operational_hold:
            raise GiveawayError('A legal hold is active.', 409)
        if action == 'withdraw-entry' and selected and selected.selected_entry_id == entry.id and selected.status not in TERMINAL_UNSUCCESSFUL:
            raise GiveawayError('Resolve withdrawal through the current selection workflow.', 409)
        if action == 'withdraw-entry' and state(campaign, now) == 'OPEN':
            # Preserve a keyed duplicate marker and minimal acceptance evidence until the retention sweep.
            entry.excluded_at = now
            entry.identity_ciphertext = b''
            entry.identity_match_key = None
            entry.state_code = entry.verified_at = None
            entry.token_hash = entry.token_expires_at = entry.delivery_ciphertext = None
        else:
            db.session.delete(entry)
        audit(campaign, actor, action, entry.id)
    return {'updated': True}
