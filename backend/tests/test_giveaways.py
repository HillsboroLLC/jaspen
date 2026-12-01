"""Synthetic local end-to-end checks. SMTP delivery is always mocked."""
import hashlib
import importlib
import re
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.giveaway import decrypt, deliver_pending, get_cipher, iso, local_days_after
from app.giveaway_models import Giveaway, GiveawayAudit, GiveawayDraw, GiveawayEntry
from app.models import Lead, User

SLUG = 'youtube-500'
PUBLIC = f'/api/v1/public/giveaways/{SLUG}'
ADMIN = f'/api/v1/admin/giveaways/{SLUG}'
ORIGIN = {'Origin': 'http://localhost:3000'}
START = datetime(2030, 3, 1, 17)
END = local_days_after(START, 14)


@pytest.fixture
def campaign(app, db, monkeypatch):
    clock = [START - timedelta(minutes=1)]
    for module_name in ('app.giveaway', 'app.routes.giveaways', 'app.routes.giveaway_admin'):
        module = importlib.import_module(module_name)
        monkeypatch.setattr(module, 'utcnow', lambda: clock[0])
    from app import limiter
    limiter.reset()
    for key, value in {
        'GIVEAWAY_ENABLED': True,
        'GIVEAWAY_MAIL_ENABLED': True,
        'GIVEAWAY_ENCRYPTION_KEY': Fernet.generate_key().decode(),
        'GIVEAWAY_FRONTEND_ORIGIN': ORIGIN['Origin'],
        'MAIL_DEFAULT_SENDER': 'local-sender@example.org',
    }.items():
        monkeypatch.setitem(app.config, key, value)
    mail = Mock()
    monkeypatch.setattr('app.giveaway.get_transactional_email_provider', lambda: mail)
    for model in (GiveawayAudit, GiveawayDraw, GiveawayEntry, Giveaway):
        model.query.delete()
    db.session.add(Giveaway(slug=SLUG))
    db.session.commit()
    yield clock, mail
    db.session.rollback()
    for model in (GiveawayAudit, GiveawayDraw, GiveawayEntry, Giveaway):
        model.query.delete()
    db.session.commit()


def admin_action(client, headers, action, body=None):
    return client.post(f'{ADMIN}/actions/{action}', headers=headers, json=body or {})


def final_approvals():
    return {
        'milestoneReached': True, 'rulesApproved': True, 'privacyApproved': True,
        'entrySystemTested': True, 'prizesPublished': True, 'sponsorAddressApproved': True,
        'effectiveAt': iso(START), 'serviceProviders': 'Synthetic processor disclosure.',
        'backupRetention': 'Synthetic backup disclosure.', 'sponsorApprovalReference': 'synthetic-review',
        'opensAt': iso(START), 'closesAt': iso(END), 'rulesVersion': 'rules-test',
        'privacyVersion': 'privacy-test', 'prizeValueCents': 100,
        'prizeItems': [{'name': 'Test prize', 'description': 'Synthetic local test fixture.'}],
    }


def activate(client, headers, clock):
    assert admin_action(client, headers, 'open', final_approvals()).status_code == 200
    assert client.get(PUBLIC).json['status'] == 'COMING_SOON'
    clock[0] = START
    response = client.get(PUBLIC)
    assert response.json['status'] == 'OPEN'
    assert response.json['closesAt'] == iso(END)
    assert response.headers['Cache-Control'] == 'no-store'


def entry_payload(email='person@example.org', **fields):
    return {
        'name': 'Test Entrant', 'email': email, 'residence': 'DC', 'ageEligible': True,
        'acceptRules': True, 'acknowledgePrivacy': True, 'rulesVersion': 'rules-test',
        'privacyVersion': 'privacy-test', **fields,
    }


def public_post(client, suffix, data, headers=ORIGIN):
    return client.post(f'{PUBLIC}/{suffix}', json=data, headers=headers)


def delivered_token(mail):
    return re.search(r'#token=([A-Za-z0-9_-]{43})', mail.send.call_args.kwargs['text_body'])[1]


def test_dormant_campaign_and_authorized_explicit_opening(client, admin_auth_headers, auth_headers, app, campaign, monkeypatch):
    clock, mail = campaign
    assert client.get(PUBLIC).json['status'] == 'COMING_SOON'
    assert public_post(client, 'entries', entry_payload()).status_code == 409
    assert admin_action(client, {}, 'open', final_approvals()).status_code == 401
    assert admin_action(client, auth_headers, 'open', final_approvals()).status_code == 403
    assert admin_action(client, admin_auth_headers, 'open', {**final_approvals(), 'milestoneReached': False}).status_code == 409
    assert admin_action(client, admin_auth_headers, 'open', {**final_approvals(), 'closesAt': iso(START + timedelta(days=14))}).status_code == 400
    assert admin_action(client, admin_auth_headers, 'open', {**final_approvals(), 'sponsorApprovalReference': None}).status_code == 400
    monkeypatch.setitem(app.config, 'GIVEAWAY_MAIL_ENABLED', False)
    assert admin_action(client, admin_auth_headers, 'open', final_approvals()).status_code == 503
    monkeypatch.setitem(app.config, 'GIVEAWAY_MAIL_ENABLED', True)
    activate(client, admin_auth_headers, clock)
    assert admin_action(client, admin_auth_headers, 'open', final_approvals()).status_code == 409
    clock[0] = END
    assert client.get(PUBLIC).json['status'] == 'CLOSED'
    assert public_post(client, 'entries', entry_payload()).status_code == 409
    mail.send.assert_not_called()


def test_entry_validation_with_hostile_payloads(client, admin_auth_headers, campaign):
    clock, mail = campaign
    activate(client, admin_auth_headers, clock)
    assert public_post(client, 'entries', entry_payload(), {'Origin': 'https://other.example'}).status_code == 403
    assert public_post(client, 'entries', entry_payload(), {}).status_code == 403
    for changes in (
        {'ageEligible': False}, {'residence': 'PR'}, {'residence': []}, {'acceptRules': 1},
        {'acknowledgePrivacy': False}, {'email': 'name@example.org\nBcc: other@example.org'},
        {'shipping': {'line1': 'Unexpected'}}, {'verified': True}, {'name': 'x' * 9000},
    ):
        result = public_post(client, 'entries', entry_payload(**changes))
        assert result.status_code in {400, 413}
    assert public_post(client, 'entries', entry_payload(rulesVersion='old-version')).status_code == 409
    assert public_post(client, 'entries', entry_payload(website='bot-value')).status_code == 202
    assert GiveawayEntry.query.count() == 0
    assert client.get(ADMIN, headers=admin_auth_headers).json['suspicious'] == 1
    mail.send.assert_not_called()


def test_email_normalization_resend_and_single_use_verification(client, db, admin_auth_headers, campaign):
    clock, mail = campaign
    activate(client, admin_auth_headers, clock)
    before = User.query.count(), Lead.query.count()
    first = public_post(client, 'entries', entry_payload(' Person@EXAMPLE.ORG '))
    second = public_post(client, 'entries', entry_payload(name='Duplicate Name'))
    assert first.json == second.json and first.status_code == second.status_code == 202
    assert 'example.org' not in first.get_data(as_text=True)
    entry = GiveawayEntry.query.one()
    assert entry.verified_at is None
    assert b'Test Entrant' not in entry.identity_ciphertext
    mail.send.assert_not_called()
    deliver_pending(SLUG)
    first_token = delivered_token(mail)
    assert first_token not in entry.token_hash
    assert entry.delivery_ciphertext is None
    assert mail.send.call_args.kwargs['recipient'] == 'person@example.org'
    assert mail.send.call_args.kwargs['reply_to'] == 'giveaways@jaspen.ai'

    assert public_post(client, 'resend', {'email': 'person@example.org'}).status_code == 202
    deliver_pending(SLUG)
    assert mail.send.call_count == 1
    clock[0] += timedelta(minutes=2)
    assert public_post(client, 'resend', {'email': 'person@example.org'}).json == first.json
    assert public_post(client, 'resend', {'email': 'missing@example.org'}).json == first.json
    deliver_pending(SLUG)
    second_token = delivered_token(mail)
    assert first_token != second_token
    assert public_post(client, 'verify', {'token': first_token}).status_code == 400
    assert public_post(client, 'verify', {'token': second_token}).status_code == 200
    assert public_post(client, 'verify', {'token': second_token}).status_code == 400
    db.session.refresh(entry)
    assert entry.verified_at == clock[0]
    assert entry.token_hash is None
    assert (User.query.count(), Lead.query.count()) == before
    assert client.get(ADMIN, headers=admin_auth_headers).json['duplicates'] == 1


def test_expired_token_and_failed_delivery_can_be_retried(client, admin_auth_headers, campaign):
    clock, mail = campaign
    activate(client, admin_auth_headers, clock)
    public_post(client, 'entries', entry_payload())
    mail.send.side_effect = RuntimeError('Synthetic SMTP failure')
    deliver_pending(SLUG)
    expired = delivered_token(mail)
    clock[0] += timedelta(hours=24)
    assert public_post(client, 'verify', {'token': expired}).status_code == 400
    mail.send.side_effect = None
    assert public_post(client, 'resend', {'email': 'person@example.org'}).status_code == 202
    deliver_pending(SLUG)
    assert public_post(client, 'verify', {'token': delivered_token(mail)}).status_code == 200


def test_draw_alternate_shipping_and_retention(client, admin_auth_headers, auth_headers, campaign, db):
    clock, mail = campaign
    activate(client, admin_auth_headers, clock)
    for email in ('one@example.org', 'two@example.org', 'unverified@example.org'):
        assert public_post(client, 'entries', entry_payload(email)).status_code == 202
        deliver_pending(SLUG)
        if not email.startswith('unverified'):
            assert public_post(client, 'verify', {'token': delivered_token(mail)}).status_code == 200
    assert admin_action(client, admin_auth_headers, 'draw').status_code == 409
    clock[0] = END
    assert client.get(f'{ADMIN}/pool', headers=auth_headers).status_code == 403
    assert client.get(f'{ADMIN}/pool', headers=admin_auth_headers).json['total'] == 2
    overlaps = client.get(f'{ADMIN}/overlaps', headers=admin_auth_headers).json
    assert overlaps['totalGroups'] == 1 and len(overlaps['groups'][0]) == 2
    assert 'example.org' not in str(overlaps)
    first = admin_action(client, admin_auth_headers, 'draw').json['selection']
    assert first['poolSize'] == 2 and first['status'] == 'SELECTED'
    evidence = db.session.get(GiveawayDraw, first['id'])
    assert evidence.pool[evidence.chosen_index] == evidence.selected_entry_id
    assert evidence.pool_digest == hashlib.sha256('\n'.join(evidence.pool).encode('ascii')).hexdigest()
    assert GiveawayAudit.query.filter_by(action='draw', subject_id=evidence.id).one().happened_at == clock[0]
    assert admin_action(client, admin_auth_headers, 'draw').status_code == 409
    assert admin_action(client, admin_auth_headers, 'record-shipping', {'drawId': first['id']}).status_code == 409
    assert admin_action(client, admin_auth_headers, 'authorize-notification', {'drawId': first['id']}).status_code == 200
    assert mail.send.call_count == 3
    assert admin_action(client, admin_auth_headers, 'record-notification', {'drawId': first['id'], 'sentAt': iso(clock[0])}).status_code == 200
    assert admin_action(client, admin_auth_headers, 'no-response', {'drawId': first['id']}).status_code == 409
    clock[0] = local_days_after(clock[0], 7)
    assert admin_action(client, admin_auth_headers, 'no-response', {'drawId': first['id']}).status_code == 200
    alternate = admin_action(client, admin_auth_headers, 'draw', {'previousDrawId': first['id']}).json['selection']
    assert alternate['entryId'] != first['entryId'] and alternate['poolSize'] == 1
    assert admin_action(client, admin_auth_headers, 'authorize-notification', {'drawId': first['id']}).status_code == 409
    for action, fields in (
        ('authorize-notification', {}), ('record-notification', {'sentAt': iso(clock[0])}),
        ('record-response', {'receivedAt': iso(clock[0])}), ('confirm-eligibility', {}),
        ('record-shipping', {'line1': '1 Test Way', 'city': 'Example', 'state': 'NC', 'postalCode': '27511'}),
    ):
        assert admin_action(client, admin_auth_headers, action, {'drawId': alternate['id'], **fields}).status_code == 200
    draw = db.session.get(GiveawayDraw, alternate['id'])
    assert b'Test Way' not in draw.shipping_ciphertext
    assert 'shipping' not in client.get(PUBLIC).json
    assert client.get(f'{ADMIN}/selection', headers=admin_auth_headers).json['shipping']['state'] == 'NC'
    assert admin_action(client, admin_auth_headers, 'record-fulfillment', {'drawId': alternate['id']}).status_code == 200
    db.session.refresh(draw)
    assert draw.shipping_ciphertext is None
    assert admin_action(client, admin_auth_headers, 'purge-unsuccessful').status_code == 409
    clock[0] = local_days_after(END, 89)
    from app import limiter
    limiter.reset()
    assert admin_action(client, admin_auth_headers, 'retention-hold', {'hold': True}).status_code == 200
    assert admin_action(client, admin_auth_headers, 'purge-unsuccessful').status_code == 409
    assert admin_action(client, admin_auth_headers, 'retention-hold', {'hold': False}).status_code == 200
    assert admin_action(client, admin_auth_headers, 'purge-unsuccessful').json['deleted'] == 2
    assert GiveawayEntry.query.count() == 1
    db.session.refresh(draw)
    assert draw.pool == [] and len(draw.pool_digest) == 64
    assert admin_action(client, admin_auth_headers, 'purge-winner', {'drawId': alternate['id']}).status_code == 200
    assert GiveawayEntry.query.count() == 0
    assert GiveawayAudit.query.filter_by(action='draw').count() == 2
    assert all('example.org' not in str(row.details) and 'Test Way' not in str(row.details) for row in GiveawayAudit.query.all())


def test_migration_adds_dormant_campaign_and_rolls_back_only_giveaway_tables():
    revision = importlib.import_module('migrations.versions.e61f90b24ca7_add_youtube_giveaway')
    engine = create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE unrelated (id integer primary key)'))
        with Operations.context(MigrationContext.configure(connection)):
            revision.upgrade()
            assert connection.execute(text("SELECT state FROM giveaways WHERE slug = 'youtube-500'")).scalar_one() == 'COMING_SOON'
            with pytest.raises(IntegrityError):
                connection.execute(text("UPDATE giveaways SET state = 'OPEN' WHERE slug = 'youtube-500'"))
            revision.downgrade()
        assert inspect(connection).get_table_names() == ['unrelated']

def test_ip_limit_ignores_spoofed_proxy_headers_and_does_not_exclude_entries(client, admin_auth_headers, campaign):
    clock, _ = campaign
    activate(client, admin_auth_headers, clock)
    for index in range(15):
        headers = {**ORIGIN, 'X-Real-IP': f'192.0.2.{index + 1}'}
        assert public_post(client, 'entries', entry_payload(f'person-{index}@example.org'), headers).status_code == 202
    assert public_post(client, 'entries', entry_payload('limit@example.org'), {
        **ORIGIN, 'X-Real-IP': '192.0.2.99',
    }).status_code == 429
    assert GiveawayEntry.query.count() == 15
    assert GiveawayEntry.query.filter(GiveawayEntry.excluded_at.is_not(None)).count() == 0

def test_cookie_csrf_and_cancelling_scheduled_opening(client, app, admin_auth_headers, campaign, monkeypatch):
    token = admin_auth_headers['Authorization'].split(' ', 1)[1]
    client.set_cookie(app.config['JWT_ACCESS_COOKIE_NAME'], token)
    monkeypatch.setitem(app.config, 'JWT_COOKIE_CSRF_PROTECT', True)
    assert admin_action(client, {}, 'open', final_approvals()).status_code == 401
    monkeypatch.setitem(app.config, 'JWT_COOKIE_CSRF_PROTECT', False)
    assert admin_action(client, {}, 'open', final_approvals()).status_code == 403
    client.delete_cookie(app.config['JWT_ACCESS_COOKIE_NAME'])
    assert admin_action(client, admin_auth_headers, 'open', final_approvals()).status_code == 200
    assert admin_action(client, admin_auth_headers, 'close').json['status'] == 'CLOSED'
    campaign[0][0] = START
    assert client.get(PUBLIC).json['status'] == 'CLOSED'
    assert public_post(client, 'entries', entry_payload()).status_code == 409

def test_pending_identity_can_be_corrected_but_verified_identity_cannot(client, admin_auth_headers, campaign):
    clock, mail = campaign
    activate(client, admin_auth_headers, clock)
    assert public_post(client, 'entries', entry_payload(name='Earlier Name')).status_code == 202
    deliver_pending(SLUG)
    stale_token = delivered_token(mail)
    clock[0] += timedelta(minutes=2)
    assert public_post(client, 'entries', entry_payload(name='Correct Name')).status_code == 202
    deliver_pending(SLUG)
    assert public_post(client, 'verify', {'token': stale_token}).status_code == 400
    assert public_post(client, 'verify', {'token': delivered_token(mail)}).status_code == 200
    clock[0] += timedelta(minutes=2)
    assert public_post(client, 'entries', entry_payload(name='Late Change')).status_code == 202
    deliver_pending(SLUG)
    cipher, _ = get_cipher()
    assert mail.send.call_count == 2
    assert decrypt(cipher, GiveawayEntry.query.one().identity_ciphertext)['name'] == 'Correct Name'
