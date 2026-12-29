# backend/app/decision_records.py
#
# Service layer for the canonical Decision Record (Constitution Art. 20-21;
# Framework §7.1). Assembles a permanent, human-readable record FROM the
# existing session + scenario stores without mutating either — the record is
# strictly additive infrastructure. See models_decision_record.py for schema
# and custody design.
#
# Lifecycle:  conversation → analysis (evidence/rubric/scorecards/
# recommendation/plan) → Decision Record (this module) → outcome tracking →
# lessons learned → [future: Library, pattern discovery, decision intelligence].

import uuid
from datetime import datetime
import hashlib
import json

from sqlalchemy.orm.attributes import flag_modified

from . import db
from .decision_facts import readable_assumptions
from .models_decision_record import (
    DecisionSignal,
    DecisionRecord,
    OptionDecision,
    DECISION_RECORD_SCHEMA_VERSION,
    DECISION_RECORD_STATUSES,
    LIBRARY_CONSENT_LEVELS,
)

DISPOSITION_PURSUE = 'pursue'
DISPOSITION_NOT_PURSUE = 'not_pursue'
DISPOSITION_STILL_EVALUATING = 'still_evaluating'
DISPOSITIONS = frozenset({
    DISPOSITION_PURSUE, DISPOSITION_NOT_PURSUE, DISPOSITION_STILL_EVALUATING,
})
PLAN_DECISION_SOURCES = frozenset({
    'build_execution_plan', 'plan_created', 'legacy_plan',
})
DISPOSITION_SOURCES = frozenset({
    'conversation', 'choice', 'plan_deleted', 'manual',
}) | PLAN_DECISION_SOURCES
DECISION_SIGNAL_KINDS = frozenset({
    'rationale', 'tradeoff', 'assumption', 'concern', 'evidence_note',
    'commitment', 'success_measure', 'review_timing',
    # A date someone else set (bid due, RFP closes). Distinct from a
    # commitment, which the customer or their team made.
    'deadline',
    # Something that must hold before a pursued option proceeds. Its status
    # changes are new rows that supersede the earlier one, so history stays.
    'condition',
})
CONDITION_STATUSES = frozenset({'open', 'met', 'not_met', 'waived'})
DECISION_SIGNAL_SOURCES = frozenset({'conversation', 'choice', 'system_event', 'connector'})


def is_plan_decision_source(source):
    """Treat historical and current plan-decision sources as one read alias."""
    return str(source or '').strip().lower() in PLAN_DECISION_SOURCES


# Fields in `record` that are DERIVED from thread storage and safe to refresh.
# Human-owned fields (final_decision, outcomes, lessons_learned, consent) live
# on dedicated columns and are never touched by re-derivation.
_DERIVED_FIELDS = (
    'decision_statement', 'conversation_summary', 'evidence_summary',
    'objectives', 'rubric', 'alternatives', 'scorecards', 'scorecard_ids',
    'recommendation', 'confidence', 'execution_plan', 'attribution', 'source',
    'decision_kit', 'decision_kit_version', 'kit_context',
)
# NOT derived, deliberately: `human_decision` mirrors the human-owned
# final_decision column. Refreshing it from a re-derivation would reset a
# recorded human decision back to "none", which is the worst thing this
# module could do. It is reconciled FROM the column instead.


def _clip(text, limit=2000):
    text = str(text or '').strip()
    return text[:limit]


def _display_name_for(user_id):
    from .models import User
    user = User.query.get(str(user_id)) if user_id else None
    if user is None:
        return None
    return str(getattr(user, 'name', None) or getattr(user, 'email', None) or '').strip() or None


def canonical_context(actor, thread_id):
    """Resolve who OWNS this thread's record and who it is ATTRIBUTED to.

    Phases 1-2 made the organization the owner of a project and left user
    identity as attribution. A Decision Record is the durable artifact derived
    from that project, so it must follow the same rule, or two members
    completing the same decision would produce two competing records and a
    departure would orphan one of them.

    Returns ``(row, organization_id, attribution_user_id)``:

      * ``organization_id`` comes from the canonical session row, NOT from the
        actor's active organization -- otherwise a member whose active org has
        since changed would file the record under the wrong organization.
      * ``attribution_user_id`` is the project's creator, so a collaborator
        refreshing a record does not become its author.
    """
    from .models import User
    from .session_access import canonical_row

    if actor is None:
        return None, None, None

    row = canonical_row(actor, thread_id, include_archived=True)
    if row is None:
        # No resolvable project, so there is no organization to attribute the
        # record to. Return None rather than falling back to the actor's active
        # organization: guessing here would file a record under whichever
        # organization the member happened to be looking at. Assembly raises
        # LookupError immediately afterwards anyway.
        return None, None, str(actor.id)

    organization_id = row.organization_id
    attribution_user_id = str(row.created_by_user_id or row.user_id or actor.id)

    # The attributed user must still exist for the record's FK; fall back to
    # the actor rather than writing a dangling reference.
    if not User.query.get(attribution_user_id):
        attribution_user_id = str(actor.id)

    return row, organization_id, attribution_user_id


def _load_thread_sources(user_id, thread_id):
    """Read-only view of one project's session payload and scenario data.

    The project is the organization's canonical row for ``thread_id`` as
    ``user_id`` (the member asking) resolves it, so a teammate reads the
    project the owner reads. When that member may not read the project, or
    no project has this id, the result is ``(None, {})``. Nothing is written.
    """
    # Local imports: routes modules import broadly at module load; deferring
    # avoids import cycles (same pattern strategy.py uses toward ai_agent).
    from .models import User
    from .project_scope import scenarios_for_thread
    from .routes.sessions import load_sessions_for_thread

    member = User.query.get(str(user_id)) if user_id is not None else None
    sessions = load_sessions_for_thread(member, thread_id) or {}
    session = None
    for key, value in (sessions.items() if isinstance(sessions, dict) else []):
        if not isinstance(value, dict):
            continue
        if str(value.get('session_id') or key) == str(thread_id) or str(key) == str(thread_id):
            session = value
            break

    all_scenarios = scenarios_for_thread(member, thread_id) or {}
    thread_data = all_scenarios.get(thread_id)
    if not isinstance(thread_data, dict):
        thread_data = {}
    return session, thread_data


def _project_thread_sources(session_row):
    """The session payload and scenario data of ONE canonical project row.

    Unlike ``_load_thread_sources`` (which reads a user's own rows by thread id
    and so cannot tell same-id projects in different organizations apart),
    this reads exactly the project the caller resolved and authorized.
    """
    from .routes.sessions import _session_row_to_payload

    session = _session_row_to_payload(session_row)
    data = session_row.scenarios_json if isinstance(session_row.scenarios_json, dict) else {}
    return session, json.loads(json.dumps(data, default=str))


def record_project_row(record):
    """The canonical project row a Decision Record belongs to, or None.

    Matched on the record's own organization (or, for a personal record, its
    attributed user with no organization), never on the thread id alone.
    """
    from .models import UserSession

    query = UserSession.query.filter_by(session_id=str(record.thread_id))
    if record.organization_id:
        query = query.filter_by(organization_id=str(record.organization_id))
    else:
        query = query.filter(
            UserSession.organization_id.is_(None), UserSession.user_id == str(record.user_id),
        )
    return query.order_by(UserSession.created_at.asc(), UserSession.id.asc()).first()


def record_scorecard_rows(record, session_row=None):
    """Scorecard index rows of the record's own project only."""
    from .models import Scorecard
    from .scorecards import project_scorecard_query

    row = session_row if session_row is not None else record_project_row(record)
    if row is not None:
        return project_scorecard_query(row, thread_id=record.thread_id).all()
    # The project row is gone: the record's own organization, or for a
    # personal record its user's rows that carry no organization.
    query = Scorecard.query.filter_by(thread_id=str(record.thread_id))
    if record.organization_id:
        return query.filter_by(organization_id=str(record.organization_id)).all()
    return query.filter(
        Scorecard.organization_id.is_(None), Scorecard.user_id == str(record.user_id),
    ).all()


def _collect_peer_scorecards(session, thread_data, *, user_id=None, thread_id=None, project_row=None):
    """Every scored artifact for the thread as a FLAT PEER LIST.

    Deliberately erases the legacy baseline/variant hierarchy: the session's
    baseline result and each scenario-store result become equal entries. This
    is the peer-to-peer shape future capabilities consume (see
    docs/peer-scorecard-migration-audit.md for the legacy-model audit).
    """
    cards = []
    seen_ids = set()

    def _add(card):
        if not isinstance(card, dict):
            return
        if card.get('jaspen_score') is None and not card.get('dimensions'):
            return
        cid = str(card.get('analysis_id') or card.get('id') or '').strip()
        if cid and cid in seen_ids:
            return
        if cid:
            seen_ids.add(cid)
        dims = card.get('dimensions') if isinstance(card.get('dimensions'), dict) else {}
        # Cards persisted by the batch path don't carry data_confidence; derive
        # it with the engine's own function so the record and the UI can never
        # disagree (Art. 1/9: one implementation, displayed = computed).
        data_confidence = card.get('data_confidence')
        if data_confidence is None and dims:
            from .routes.strategy import _data_confidence_from_dimensions
            # Pass the card's own weights. Confidence is now weighted by the
            # rubric, so deriving it here without them would reproduce the
            # unweighted mean and reintroduce exactly the disagreement between
            # the record and the UI that this branch exists to prevent.
            data_confidence = _data_confidence_from_dimensions(
                dims, card.get('scoring_weights')
            )
        cards.append({
            'id': cid or None,
            'option_key': str(card.get('option_key') or '').strip() or None,
            'name': str(card.get('project_name') or card.get('name') or card.get('label') or 'Option').strip(),
            'jaspen_score': card.get('jaspen_score'),
            'score_category': card.get('score_category'),
            'data_confidence': data_confidence,
            'dimensions': {
                key: {
                    'label': (dim or {}).get('label') or key,
                    'score': (dim or {}).get('score'),
                    'confidence': (dim or {}).get('confidence'),
                    'source': (dim or {}).get('source'),
                    'rationale': _clip((dim or {}).get('rationale'), 500),
                }
                for key, dim in dims.items() if isinstance(dim, dict)
            },
            'executive_summary': _clip(card.get('executive_summary')),
            'key_insights': card.get('key_insights') if isinstance(card.get('key_insights'), list) else [],
            'top_risks': card.get('top_risks') if isinstance(card.get('top_risks'), list) else [],
            'evidence_profile': card.get('evidence_profile') if isinstance(card.get('evidence_profile'), dict) else {},
            'assumptions': readable_assumptions(card.get('assumptions')),
            'attributes': card.get('attributes') if isinstance(card.get('attributes'), dict) else {},
            'metrics': card.get('metrics') if isinstance(card.get('metrics'), dict) else {},
            'gates': card.get('gates') if isinstance(card.get('gates'), list) else [],
            'recommendation': card.get('recommendation') if isinstance(card.get('recommendation'), dict) else None,
            'decision_kit': card.get('decision_kit'),
            'decision_kit_version': card.get('decision_kit_version'),
            'generated_at': card.get('timestamp') or card.get('createdAt'),
        })

    if user_id is not None and thread_id is not None:
        from .scorecards import collect_peer_scorecards
        for peer in collect_peer_scorecards(
            user_id,
            thread_id,
            legacy_session=session,
            legacy_thread_data=thread_data,
            project_row=project_row,
        ):
            _add(peer)
        return cards

    if isinstance(session, dict):
        result = session.get('result')
        if isinstance(result, dict):
            _add(result)
            for snap in (result.get('scorecard_snapshots') or []):
                _add(snap)

    scenarios = thread_data.get('scenarios')
    if isinstance(scenarios, dict):
        for scenario in scenarios.values():
            if isinstance(scenario, dict):
                _add(scenario.get('result'))

    return cards


def _summarize_conversation(session, max_turns=12):
    """Compact human-readable digest of the conversation (not a transcript)."""
    if not isinstance(session, dict):
        return ''
    history = session.get('chat_history')
    if not isinstance(history, list):
        return ''
    lines = []
    for msg in history[-max_turns:]:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get('role') or '').lower()
        content = str(msg.get('content') or msg.get('text') or '').strip()
        if not content or content.startswith('{'):
            continue
        speaker = 'User' if role in ('user', 'human') else 'Jaspen'
        lines.append(f'{speaker}: {_clip(content, 300)}')
    return '\n'.join(lines[-max_turns:])


def _summarize_evidence(cards):
    """Evidence summary derived from dimension confidence/source grades —
    honest by construction (Art. 11/12): reports what was graded, not prose."""
    counts = {'high': 0, 'medium': 0, 'low': 0, 'assumed': 0}
    sources = {}
    for card in cards:
        for dim in (card.get('dimensions') or {}).values():
            conf = str(dim.get('confidence') or '').lower()
            if conf in counts:
                counts[conf] += 1
            src = str(dim.get('source') or '').lower() or 'unspecified'
            sources[src] = sources.get(src, 0) + 1
    total = sum(counts.values())
    return {
        'dimension_confidence_counts': counts,
        'evidence_sources': sources,
        'graded_dimensions': total,
    }


def assemble_record_payload(user_id, thread_id, *, actor_user_id=None, session_row=None):
    """Derive the canonical Decision Record payload for a thread.

    `user_id` is the ATTRIBUTION identity -- the project's creator -- and is
    what the thread's sources and scorecards are read under, so the same
    evidence set is assembled no matter which member triggered the refresh.
    `actor_user_id` is whoever triggered it, recorded as a contributor.

    Returns (payload, promoted) where `promoted` carries values for the
    queryable columns. Raises LookupError when the thread has no analyzable
    content at all.
    """
    # The record is assembled from the ONE canonical project the caller
    # resolved, never from rows looked up by user and thread id: the same user
    # can have scored same-id projects in more than one organization.
    if session_row is None:
        raise LookupError(f'No conversation or analysis found for thread {thread_id}')
    session, thread_data = _project_thread_sources(session_row)
    cards = _collect_peer_scorecards(
        session,
        thread_data,
        user_id=user_id,
        thread_id=thread_id,
        project_row=session_row,
    )

    rubric = session.get('scoring_rubric') if isinstance(session.get('scoring_rubric'), dict) else None
    portfolio = session.get('portfolio_summary') if isinstance(session.get('portfolio_summary'), dict) else {}
    wbs = thread_data.get('project_wbs')
    objective = str(session.get('strategy_objective') or 'balanced')

    title = _clip(session.get('name') or f'Decision {thread_id}', 255) or 'Untitled decision'
    decision_statement = _clip(session.get('name'), 500)

    # Confidence: the honest aggregate — per-card data_confidence, never a
    # model-authored overall number (Art. 1: code does the math).
    confidences = [c.get('data_confidence') for c in cards if isinstance(c.get('data_confidence'), (int, float))]
    confidence = {
        'per_card': {c['name']: c.get('data_confidence') for c in cards},
        'mean': round(sum(confidences) / len(confidences), 1) if confidences else None,
    }

    payload = {
        'schema_version': DECISION_RECORD_SCHEMA_VERSION,
        'decision_statement': decision_statement,
        'decision_owner': str(user_id),
        'conversation_summary': _summarize_conversation(session),
        'evidence_summary': _summarize_evidence(cards),
        'objectives': {'strategy_objective': objective},
        'decision_kit': session.get('decision_kit'),
        'decision_kit_version': session.get('decision_kit_version'),
        'kit_context': session.get('kit_context') if isinstance(session.get('kit_context'), dict) else {},
        'rubric': rubric,
        'alternatives': [c['name'] for c in cards],
        'scorecards': cards,                       # flat peer list, no baseline flag
        # Separately addressable evidence. The full cards stay above; this is
        # the stable-id index so a future retrieval layer can reference the
        # durable Scorecard rows without re-parsing the payload.
        'scorecard_ids': [c['id'] for c in cards if c.get('id')],

        # AI OUTPUT. Article 4: the human decides. This is the model's
        # recommendation and must never be read as the organization's
        # decision -- see `human_decision` below, which is the only place a
        # decision can live.
        'recommendation': _clip(portfolio.get('recommended_sequence'), 2000) or None,

        # HUMAN DECISION. Deliberately empty at derivation time: nothing in
        # the product currently captures a final human decision, so recording
        # one here would be an invention. `recorded: False` states that
        # absence explicitly rather than letting a reader infer that the
        # recommendation above was adopted. record_final_decision() is the only
        # writer, and it advances status to 'decided'.
        'human_decision': {
            'recorded': False,
            'decision': None,
            'decided_at': None,
            'decided_by_user_id': None,
        },

        'confidence': confidence,
        'execution_plan': wbs if isinstance(wbs, (dict, list)) else None,
        'attribution': {
            'created_by_user_id': str(user_id),
            # Name snapshot so authorship survives the FK being nulled when a
            # person leaves. The record stays attributable; only the live link
            # to a user row goes away.
            'created_by_name': _display_name_for(user_id),
            'last_refreshed_by_user_id': str(actor_user_id or user_id),
            'last_refreshed_at': datetime.utcnow().isoformat(),
        },
        'derived_at': datetime.utcnow().isoformat(),
        'source': {
            'thread_id': thread_id,
            # Visibility SNAPSHOT of the project this was derived from. A
            # Decision Record is durable and outlives its session, so once the
            # project is purged there is no live visibility signal left to
            # authorize against. Snapshotting it here keeps the fallback
            # principled instead of guessing -- see can_read_record().
            'visibility': str((session or {}).get('visibility') or 'private').strip().lower(),
            'shared_with_user_ids': [
                str(uid) for uid in ((session or {}).get('shared_with_user_ids') or [])
                if str(uid or '').strip()
            ],
        },
    }
    promoted = {
        'title': title,
        'decision_statement': decision_statement or None,
    }
    return payload, promoted


def can_read_record(record, user, membership=None, *, session_row=None, session_loaded=False):
    """May this user read this Decision Record?

    A record is a durable artifact DERIVED from a project, so it inherits that
    project's access rules rather than inventing its own. This is an adapter
    over the session chokepoint in app/session_access.py -- deliberately not a
    second authorization system.

    Two cases:

      * The project still exists -> defer entirely to can_read_session(), so
        record access and project access can never disagree.
      * The project has been purged (records outlive their sessions, which is
        the point of them) -> fall back to the visibility SNAPSHOT taken at
        derivation time, applying the same private/team/specific rules.

    Organization membership is required first in both cases, so a stale
    organization_id cannot leak a record to someone who has since been removed.
    """
    from .models import UserSession  # noqa: F401  (documents the relationship)
    from .orgs import active_membership_for_user
    from .session_access import can_read_session

    if record is None or user is None:
        return False

    uid = str(user.id)
    org_id = getattr(record, 'organization_id', None)

    # A record with no organization is personal-scope: attribution decides.
    if not org_id:
        return str(record.user_id or '') == uid

    if membership is None:
        membership = active_membership_for_user(org_id, uid)
    if membership is None:
        return False

    # The record's OWN project (its organization's row for the thread), never
    # the caller's active-organization resolution: a same-id project in
    # another organization must not stand in for it (P2e-C1).
    row = session_row if session_loaded else record_project_row(record)
    if row is not None:
        return can_read_session(row, user, membership=membership)

    # Project gone: use the snapshot.
    payload = record.record if isinstance(record.record, dict) else {}
    source = payload.get('source') if isinstance(payload.get('source'), dict) else {}
    visibility = str(source.get('visibility') or 'private').strip().lower()

    if str(record.user_id or '') == uid:
        return True
    if visibility == 'team':
        return True
    if visibility == 'specific':
        shared = source.get('shared_with_user_ids')
        shared = shared if isinstance(shared, list) else []
        return uid in {str(item or '').strip() for item in shared}
    return False


def can_write_record(record, user, *, session_row=None, session_loaded=False):
    """May this user change this Decision Record (human decision, outcomes,
    lessons, consent, supersession)?

    Read access to the record AND write access to the record's own project
    (``record_project_row``), whatever organization the caller has active.

    A record whose project no longer exists (records outlive purged projects)
    still needs an editing role in the record's OWN organization: a viewer
    never writes, even on work they created. A legacy personal record keeps
    the author-only rule.
    """
    from .orgs import active_membership_for_user, can_edit_projects, normalize_org_role
    from .session_access import can_write_session

    if not can_read_record(record, user, session_row=session_row, session_loaded=session_loaded):
        return False
    row = session_row if session_loaded else record_project_row(record)
    if row is not None:
        return bool(can_write_session(row, user))
    org_id = getattr(record, 'organization_id', None)
    if not org_id:
        return str(record.user_id or '') == str(user.id)
    membership = active_membership_for_user(org_id, str(user.id))
    return membership is not None and can_edit_projects(normalize_org_role(membership.role))


def _find_existing_record(organization_id, attribution_user_id, thread_id):
    """The canonical record for this thread.

    Identity is (organization_id, thread_id) whenever the thread has an
    organization -- which, post-Phase-1, is every thread except a personal
    sentinel. Keying on (user_id, thread_id) as this used to would give each
    member of a team their own private record of the same decision, which is
    the exact fork Phase 1 removed at the session layer.

    The user-scoped lookup survives only as a fallback for a thread with no
    organization, and as a migration path: a record written under the old
    per-user identity is found and adopted rather than duplicated.
    """
    tid = str(thread_id)
    if organization_id:
        found = (
            DecisionRecord.query
            .filter_by(organization_id=str(organization_id), thread_id=tid)
            .order_by(DecisionRecord.created_at.asc())
            .first()
        )
        if found is not None:
            return found

    return (
        DecisionRecord.query
        .filter_by(user_id=str(attribution_user_id), thread_id=tid)
        .order_by(DecisionRecord.created_at.asc())
        .first()
    )


def _iso_datetime(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip().replace('Z', '+00:00')).isoformat()
        except ValueError:
            return None
    return None


def _with_first_scored_times(payload, *, existing_payload=None, session_row=None, record_created_at=None):
    """Stamp each option once from durable scorecard rows, preserving older snapshots."""
    from .models import Scorecard

    payload = {**(payload if isinstance(payload, dict) else {})}
    cards = [dict(card) for card in (payload.get('scorecards') or []) if isinstance(card, dict)]
    old_cards = (existing_payload or {}).get('scorecards') if isinstance(existing_payload, dict) else []
    # A DecisionRecord is the durable score history. Archiving or purging the
    # operational Scorecard rows must not make an already-scored option vanish.
    live_ids = {str(card.get('id') or card.get('analysis_id') or '') for card in cards}
    for old in old_cards if isinstance(old_cards, list) else []:
        old_id = str(old.get('id') or old.get('analysis_id') or '') if isinstance(old, dict) else ''
        if old_id and old_id not in live_ids:
            cards.append(dict(old))
            live_ids.add(old_id)
    preserved = {}
    for card in old_cards if isinstance(old_cards, list) else []:
        if not isinstance(card, dict):
            continue
        key = str(card.get('option_key') or f"scorecard:{card.get('id') or ''}").strip()
        if key and card.get('first_scored_at'):
            preserved[key] = (card.get('first_scored_at'), card.get('first_scored_source'))

    thread_id = str(payload.get('source', {}).get('thread_id') or getattr(session_row, 'session_id', '') or '')
    rows = []
    if thread_id and session_row is not None:
        from .scorecards import project_scorecard_query
        rows = project_scorecard_query(session_row, thread_id=thread_id).order_by(
            Scorecard.created_at.asc(), Scorecard.id.asc(),
        ).all()
    earliest = {}
    for row in rows:
        data = row.data if isinstance(row.data, dict) else {}
        key = str(data.get('option_key') or f'scorecard:{row.id}').strip()
        if key and key not in earliest and row.created_at:
            earliest[key] = row.created_at.isoformat()

    registry = {}
    if session_row is not None:
        session_payload = dict(session_row.payload or {})
        registry = dict(session_payload.get('option_registry') or {})
    for card in cards:
        key = str(card.get('option_key') or f"scorecard:{card.get('id') or ''}").strip()
        if not key:
            continue
        if key in preserved:
            first_at, source = preserved[key]
        elif key in earliest:
            first_at, source = earliest[key], 'scorecard.created_at'
        else:
            generated_field = 'generated_at' if card.get('generated_at') else 'createdAt'
            first_at = _iso_datetime(card.get(generated_field))
            source = f'scorecard.{generated_field}' if first_at else None
            if not first_at:
                first_at = _iso_datetime(record_created_at)
                source = 'decision_record.created_at' if first_at else None
        card['first_scored_at'] = first_at
        card['first_scored_source'] = source
        if key in registry and isinstance(registry[key], dict) and not registry[key].get('first_scored_at'):
            registry[key] = {**registry[key], 'first_scored_at': first_at, 'first_scored_source': source}
    payload['scorecards'] = cards
    payload['scorecard_ids'] = [card.get('id') for card in cards if card.get('id')]
    if session_row is not None and registry:
        session_payload = dict(session_row.payload or {})
        session_payload['option_registry'] = registry
        session_row.payload = session_payload
        flag_modified(session_row, 'payload')
    return payload


def create_or_refresh_record(user, thread_id, *, session_row=None):
    """One active record per thread. Creating twice refreshes the DERIVED
    analysis fields and never touches human-owned fields (final decision,
    outcomes, lessons, consent, advanced status).

    ``session_row`` is the project the caller already authorized (an AI turn's
    project). When given, the record is filed under THAT project's
    organization, whatever organization the member has active right now.
    """
    if session_row is not None and str(session_row.session_id) == str(thread_id):
        attribution_user_id = str(session_row.created_by_user_id or session_row.user_id or user.id)
        from .models import User
        if not User.query.get(attribution_user_id):
            attribution_user_id = str(user.id)
        organization_id = session_row.organization_id
    else:
        session_row, organization_id, attribution_user_id = canonical_context(user, thread_id)
    attribution_user_id = attribution_user_id or str(user.id)

    payload, promoted = assemble_record_payload(
        attribution_user_id, thread_id, actor_user_id=user.id, session_row=session_row,
    )

    existing = _find_existing_record(organization_id, attribution_user_id, thread_id)
    payload = _with_first_scored_times(
        payload,
        existing_payload=existing.record if existing else None,
        session_row=session_row,
        record_created_at=existing.created_at if existing else datetime.utcnow(),
    )
    if existing:
        # Copy BEFORE mutating: mutating the loaded dict in place makes
        # SQLAlchemy's flush-time comparison see old == new and skip the
        # UPDATE entirely (the mutable-JSON trap). flag_modified is added as
        # belt-and-braces so the column is always written.
        record_json = {**(existing.record if isinstance(existing.record, dict) else {})}
        for field in _DERIVED_FIELDS:
            if field in payload:
                record_json[field] = payload[field]
        record_json['derived_at'] = payload['derived_at']
        record_json['schema_version'] = payload['schema_version']
        # Reconcile the human-decision block FROM the column, so a refresh can
        # neither invent a decision nor erase one that was recorded.
        record_json['human_decision'] = _human_decision_block(existing)
        existing.record = record_json
        flag_modified(existing, 'record')
        existing.schema_version = DECISION_RECORD_SCHEMA_VERSION
        existing.title = promoted['title']
        existing.decision_type = payload.get('decision_kit') or existing.decision_type
        if not existing.decision_statement:
            existing.decision_statement = promoted['decision_statement']
        # Only advance in_analysis → recorded; never regress a decided record.
        if existing.status == 'in_analysis' and payload.get('scorecards'):
            existing.status = 'recorded'
        existing.updated_at = datetime.utcnow()
        db.session.commit()
        return existing, False

    record = DecisionRecord(
        # ATTRIBUTION, not ownership: the project's creator, so a collaborator
        # completing the decision does not become its author.
        user_id=attribution_user_id,
        # OWNERSHIP: taken from the canonical session row rather than the
        # actor's active organization, which may since have changed.
        organization_id=organization_id,
        thread_id=str(thread_id),
        title=promoted['title'],
        decision_statement=promoted['decision_statement'],
        decision_type=payload.get('decision_kit'),
        # 'recorded' means the analysis is captured. It is NOT 'decided':
        # advancing that far requires an actual human decision signal, which
        # only record_final_decision() supplies.
        status='recorded' if payload.get('scorecards') else 'in_analysis',
        record=payload,
    )
    db.session.add(record)
    db.session.commit()
    return record, True


def _human_decision_block(record):
    """The record's human-decision state, derived from its own columns."""
    option_rows = current_option_decisions(record)
    decided = bool(record.final_decision or option_rows)
    return {
        'recorded': decided,
        'decision': record.final_decision if record.final_decision else None,
        'option_decisions': [row.to_dict() for row in option_rows],
        'decided_at': record.decided_at.isoformat() if record.final_decision and record.decided_at else None,
        'decided_by_user_id': (record.record or {}).get('human_decision', {}).get('decided_by_user_id')
        if isinstance(record.record, dict) else None,
    }


def _option_decision_successor(decision):
    if decision is None:
        return None
    return OptionDecision.query.filter_by(supersedes_id=str(decision.id)).first()


def current_option_decisions(record):
    """Return the one current human decision for each option on this record."""
    rows = (
        OptionDecision.query
        .filter_by(decision_record_id=str(record.id))
        .order_by(OptionDecision.decided_at.desc(), OptionDecision.created_at.desc())
        .all()
    )
    superseded_ids = {str(row.supersedes_id) for row in rows if row.supersedes_id}
    current = {}
    for row in rows:
        if str(row.id) in superseded_ids:
            continue
        current.setdefault(str(row.option_key), row)
    return list(current.values())


def current_option_decision(record, option_key):
    wanted = str(option_key or '').strip()
    if not wanted:
        return None
    return next(
        (row for row in current_option_decisions(record) if str(row.option_key) == wanted),
        None,
    )


def option_decision_display_text(decision):
    """Canonical user-facing wording for one recorded option decision."""
    if decision is None:
        return None
    option_name = str(decision.option_name or 'this option').strip()
    if is_plan_decision_source(decision.source):
        if isinstance(decision.override_info, dict) and decision.override_info:
            return f"pursuing {option_name} despite Jaspen's No-Bid"
        return f'moving forward with {option_name}'
    return str(decision.final_decision or '').strip() or None


def recorded_option_decision_summary(actor, thread_id, scorecard):
    """Return the current human decision for exactly one scorecard option.

    The option key is the boundary: a parent record or sibling option can never
    supply the decision shown on this card. Reads never create or refresh a
    Decision Record.
    """
    card = scorecard if isinstance(scorecard, dict) else {}
    option_key = execution_option_key(card)
    if actor is None or not option_key:
        return None
    _row, organization_id, attribution_user_id = canonical_context(actor, thread_id)
    record = _find_existing_record(organization_id, attribution_user_id or actor.id, thread_id)
    decision = current_option_decision(record, option_key) if record is not None else None
    if decision is None:
        return None
    option_name = str(
        decision.option_name
        or card.get('project_name')
        or card.get('name')
        or card.get('label')
        or 'this option'
    ).strip()
    return {
        'option_name': option_name,
        'final_decision': str(decision.final_decision or '').strip(),
        'display_text': option_decision_display_text(decision),
        'disposition': decision.disposition,
        'source': decision.source,
        'plan_decision': is_plan_decision_source(decision.source),
    }


def option_decision_history(record, option_key):
    wanted = str(option_key or '').strip()
    if not wanted:
        return []
    return (
        OptionDecision.query
        .filter_by(decision_record_id=str(record.id), option_key=wanted)
        .order_by(OptionDecision.decided_at.desc(), OptionDecision.created_at.desc())
        .all()
    )


def _sync_option_decision_summary(record):
    """Persist the session-level portfolio view of current option decisions."""
    rows = current_option_decisions(record)
    summary = []
    for row in sorted(rows, key=lambda item: (str(item.option_name or ''), str(item.option_key))):
        item = row.to_dict()
        item['current_state'] = CURRENT
        item['replaces_earlier_decision'] = bool(row.supersedes_id)
        summary.append(item)
    record_json = {**(record.record if isinstance(record.record, dict) else {})}
    record_json['option_decisions'] = summary
    record_json['human_decision'] = _human_decision_block(record)
    record.record = record_json
    flag_modified(record, 'record')


def record_option_decision(
    record,
    option_key,
    final_decision_text,
    *,
    decided_by_user_id=None,
    decided_by_name=None,
    source='manual',
    option_name=None,
    rationale=None,
    kit_verdict=None,
    override_info=None,
    disposition=None,
    user_quote=None,
    basis_snapshot=None,
    capture_metadata=None,
    decided_at=None,
):
    """Append an option-scoped decision and supersede only that option's prior one."""
    wanted = str(option_key or '').strip()
    final_text = _clip(final_decision_text, 4000)
    if not wanted:
        raise ValueError('option_key is required for an option decision')
    if not final_text:
        raise ValueError('final_decision is required')
    source = str(source or 'manual').strip().lower()
    if source not in DISPOSITION_SOURCES:
        raise ValueError('invalid decision source')
    if disposition is None:
        verdict = (kit_verdict or {}).get('verdict_key') if isinstance(kit_verdict, dict) else None
        disposition = {
            'advance': DISPOSITION_PURSUE,
            'advance_with_conditions': DISPOSITION_PURSUE,
            'decline': DISPOSITION_NOT_PURSUE,
            'deferred': DISPOSITION_STILL_EVALUATING,
        }.get(verdict)
        if disposition is None and source == 'manual':
            # The legacy panel's action is explicitly "record this option";
            # generic panels have no kit verdict, but the act itself is a
            # human choice. This is source semantics, never text parsing.
            disposition = DISPOSITION_PURSUE
        if disposition is None and is_plan_decision_source(source):
            disposition = DISPOSITION_PURSUE
    if disposition not in DISPOSITIONS:
        raise ValueError('disposition is required and must use the canonical vocabulary')

    prior = current_option_decision(record, wanted)
    normalized_verdict = kit_verdict if isinstance(kit_verdict, dict) else None
    normalized_override = override_info if isinstance(override_info, dict) else None
    normalized_rationale = _clip(rationale, 4000) or None
    normalized_name = _clip(option_name, 255) or None
    normalized_quote = _clip(user_quote, 4000) or None
    normalized_basis = basis_snapshot if isinstance(basis_snapshot, dict) else None
    normalized_metadata = capture_metadata if isinstance(capture_metadata, dict) else {}

    # Repeating the same human act is idempotent. This is what prevents an
    # existing plan rebuild from manufacturing another decision or prompting.
    if prior is not None and (
        prior.final_decision == final_text
        and (
            prior.source == source
            or (is_plan_decision_source(prior.source) and is_plan_decision_source(source))
        )
        and prior.disposition == disposition
        and (prior.kit_verdict or None) == normalized_verdict
        and (prior.rationale or None) == normalized_rationale
    ):
        return prior, False

    now = datetime.utcnow()
    row = OptionDecision(
        decision_record_id=str(record.id),
        option_key=wanted,
        option_name=normalized_name or (prior.option_name if prior else None),
        final_decision=final_text,
        rationale=normalized_rationale,
        source=source,
        disposition=disposition,
        user_quote=normalized_quote,
        basis_snapshot=normalized_basis,
        capture_metadata=normalized_metadata,
        kit_verdict=normalized_verdict,
        override_info=normalized_override,
        decided_by_user_id=str(decided_by_user_id) if decided_by_user_id else None,
        decided_by_name=_clip(decided_by_name, 255) or _display_name_for(decided_by_user_id),
        supersedes_id=str(prior.id) if prior else None,
        decided_at=decided_at or now,
    )
    if prior is not None:
        prior.superseded_at = now
        prior.updated_at = now
    db.session.add(row)
    db.session.flush()

    record.status = 'decided'
    record.updated_at = now
    _sync_option_decision_summary(record)
    db.session.commit()
    return row, True


def record_final_decision(record, final_decision_text, decided_by_user_id=None):
    """Capture the FINAL HUMAN DECISION -- the only writer of that field.

    Article 4: the human decides. Nothing in the derivation path may call this;
    a model recommendation never becomes the organization's decision without a
    human signal passing through here.
    """
    record.final_decision = _clip(final_decision_text, 4000) or None
    if record.final_decision:
        record.status = 'decided'
        record.decided_at = datetime.utcnow()

    record_json = {**(record.record if isinstance(record.record, dict) else {})}
    block = _human_decision_block(record)
    if decided_by_user_id and record.final_decision:
        block['decided_by_user_id'] = str(decided_by_user_id)
    record_json['human_decision'] = block
    record.record = record_json
    flag_modified(record, 'record')

    record.updated_at = datetime.utcnow()
    db.session.commit()
    return record


def find_execution_plan_decision(user, thread_id, option_key, *, decision_kit=None):
    """Return the option-scoped recorded decision that authorizes a plan build."""
    _row, organization_id, attribution_user_id = canonical_context(user, thread_id)
    wanted_key = str(option_key or '').strip()
    record = _find_existing_record(organization_id, attribution_user_id or user.id, thread_id)
    if record is None:
        return None
    option_decision = current_option_decision(record, wanted_key)
    if option_decision is not None:
        if option_decision.disposition and option_decision.disposition != DISPOSITION_PURSUE:
            # Not pursued or still being evaluated is never a plan decision.
            return None
        verdict = option_decision.kit_verdict if isinstance(option_decision.kit_verdict, dict) else {}
        if decision_kit and verdict.get('verdict_key') not in {'advance', 'advance_with_conditions'}:
            return None
        return option_decision

    # Compatibility for an unmigrated legacy row. Production migration maps
    # identifiable rows into OptionDecision; this keeps db.create_all fixtures
    # and restored snapshots safe without treating an unscoped decision as an
    # authorization for every option.
    if record.final_decision:
        record_json = record.record if isinstance(record.record, dict) else {}
        verdict = record_json.get('kit_verdict') if isinstance(record_json.get('kit_verdict'), dict) else {}
        recorded_key = str(verdict.get('option_key') or record_json.get('execution_option_key') or '').strip()
        if recorded_key == wanted_key:
            if decision_kit and verdict.get('verdict_key') not in {'advance', 'advance_with_conditions'}:
                return None
            return record
    return None


def record_execution_plan_decision(
    user, thread_id, scorecard, *, decision_kit=None, plan_built=False,
    basis_snapshot=None,
):
    """Record the user's successful Build-plan choice through the shared writer.

    A successfully saved plan is the human decision signal. This helper
    deliberately composes ``create_or_refresh_record`` and the shared option-
    decision writer so execution planning cannot grow a second, incompatible
    decision-record implementation.
    """
    card = scorecard if isinstance(scorecard, dict) else {}
    option_name = str(
        card.get('project_name') or card.get('name') or card.get('label') or 'this option'
    ).strip()
    scorecard_id = str(card.get('id') or card.get('analysis_id') or '').strip()
    option_key = execution_option_key(card)
    recommendation = card.get('recommendation') if isinstance(card.get('recommendation'), dict) else {}
    failed_checks = [
        str(gate.get('label') or gate.get('key')).strip()
        for gate in (card.get('gates') or [])
        if isinstance(gate, dict)
        and str(gate.get('status') or '').strip().lower() == 'fail'
        and str(gate.get('label') or gate.get('key') or '').strip()
    ]
    recommended_key = str(recommendation.get('verdict_key') or '').strip()
    is_override = recommended_key == 'decline' or bool(failed_checks)
    override_reason = 'User explicitly chose Build plan anyway.' if is_override else None

    record, _created = create_or_refresh_record(user, thread_id)
    kit_verdict = None
    override_info = ({
        'override_of': (
            'decline' if recommended_key == 'decline' else 'failed_required_check'
        ),
        'override_reason': override_reason,
        'failed_check_labels': failed_checks,
    } if is_override else None)
    if decision_kit:
        verdict_key = recommended_key if recommended_key in {'advance', 'advance_with_conditions'} else 'advance'
        vocabulary = decision_kit.get('verdict_vocabulary') or {}
        kit_verdict = {
            'verdict_key': verdict_key,
            'label': vocabulary.get(verdict_key) or verdict_key,
            'option_key': option_key,
            'scorecard_id': scorecard_id,
            'recommendation_snapshot': recommendation,
            'conditions_accepted': [],
            'source': 'build_execution_plan',
            'override_of': (
                'decline' if recommended_key == 'decline' else
                'failed_required_check' if failed_checks else None
            ),
            'override_reason': override_reason,
            'failed_check_labels': failed_checks,
        }
        record.decision_type = (record.record or {}).get('decision_kit') or record.decision_type
    decision_text = (
        f'Moving forward with {option_name} — execution plan built.'
        if plan_built else f'Moving forward with {option_name}.'
    )
    prior = current_option_decision(record, option_key)
    if (
        prior is not None
        and prior.disposition == DISPOSITION_PURSUE
        and not is_plan_decision_source(prior.source)
    ):
        # The customer already said they are pursuing this option, in their
        # own words. Building its plan carries that decision out; it is not a
        # new decision, so their row (quote, reason, conditions) stays current.
        return prior
    if (
        plan_built
        and prior is not None
        and is_plan_decision_source(prior.source)
        and prior.final_decision == f'Moving forward with {option_name}.'
    ):
        # This is completion metadata for the same human decision, not a new
        # decision event. Update it only after the caller has saved the plan.
        now = datetime.utcnow()
        prior.final_decision = decision_text
        if basis_snapshot is not None and prior.basis_snapshot is None:
            prior.basis_snapshot = basis_snapshot
        prior.updated_at = now
        record.updated_at = now
        _sync_option_decision_summary(record)
        db.session.commit()
        return prior

    option_decision, _created_decision = record_option_decision(
        record,
        option_key,
        decision_text,
        decided_by_user_id=user.id,
        source='plan_created',
        disposition=DISPOSITION_PURSUE,
        option_name=option_name,
        rationale=override_reason,
        kit_verdict=kit_verdict,
        override_info=override_info,
        basis_snapshot=basis_snapshot,
    )
    return option_decision


def execution_option_key(scorecard):
    """Canonical option identity, with a stable legacy scorecard fallback."""
    card = scorecard if isinstance(scorecard, dict) else {}
    key = str(card.get('option_key') or '').strip()
    if key:
        return key
    scorecard_id = str(card.get('id') or card.get('analysis_id') or '').strip()
    return f'scorecard:{scorecard_id}' if scorecard_id else ''


def option_dispositions(
    record, *, session=None, scorecard_rows=None, decision_rows=None,
    decision_signal_rows=None,
):
    """Return the deterministic option-state read model and reconciliation."""
    from .models import UserSession

    payload = record.record if isinstance(record.record, dict) else {}
    cards = [card for card in (payload.get('scorecards') or []) if isinstance(card, dict)]
    option_cards = {}
    for card in cards:
        key = execution_option_key(card)
        if key:
            option_cards.setdefault(key, []).append(card)

    if session is None:
        session = record_project_row(record)
    rows = scorecard_rows
    if rows is None:
        rows = record_scorecard_rows(
            record, session_row=session if isinstance(session, UserSession) else None,
        )
    rows_by_option = {}
    for row in rows or []:
        data = row.data if isinstance(row.data, dict) else {}
        key = str(data.get('option_key') or f'scorecard:{row.id}').strip()
        rows_by_option.setdefault(key, []).append(row)

    scenarios = (
        session.scenarios_json if hasattr(session, 'scenarios_json')
        else session.get('scenarios_json') if isinstance(session, dict) else {}
    )
    scenarios = scenarios if isinstance(scenarios, dict) else {}
    plans = scenarios.get('wbs_by_scorecard') if isinstance(scenarios.get('wbs_by_scorecard'), dict) else {}
    if not plans and isinstance(scenarios.get('project_wbs'), dict):
        legacy = scenarios['project_wbs']
        legacy_id = str(legacy.get('scorecard_id') or '').strip()
        if legacy_id:
            plans = {legacy_id: legacy}

    if decision_rows is None:
        decision_rows = (
            OptionDecision.query.filter_by(decision_record_id=str(record.id))
            .order_by(OptionDecision.decided_at.asc(), OptionDecision.created_at.asc()).all()
        )
    else:
        decision_rows = sorted(
            decision_rows,
            key=lambda item: (item.decided_at or datetime.min, item.created_at or datetime.min),
        )
    history_by_option = {}
    superseded_ids = {str(row.supersedes_id) for row in decision_rows if row.supersedes_id}
    current = {}
    for row in decision_rows:
        history_by_option.setdefault(str(row.option_key), []).append(row)
        if str(row.id) not in superseded_ids:
            current[str(row.option_key)] = row

    session_archived = bool(
        getattr(session, 'archived_at', None)
        if not isinstance(session, dict) else session.get('archived_at')
    )
    options = []
    counts = {'pursued': 0, 'not_pursued': 0, 'open': 0, 'archived': 0}
    conditions_by_option = {}
    signals = decision_signals_for(record) if decision_signal_rows is None else decision_signal_rows
    for signal in current_decision_signals(signals):
        if signal.kind == 'condition' and signal.option_key:
            status = str((signal.structured or {}).get('status') or 'open')
            bucket = conditions_by_option.setdefault(signal.option_key, {})
            bucket[status] = bucket.get(status, 0) + 1
    for key, grouped_cards in option_cards.items():
        card_ids = {str(card.get('id') or card.get('analysis_id') or '') for card in grouped_cards}
        option_plans = [plan for plan_id, plan in plans.items() if str(plan_id) in card_ids and isinstance(plan, dict)]
        plan_ids = [str(plan_id) for plan_id in plans if str(plan_id) in card_ids]
        plan_times = sorted(
            value for value in (_iso_datetime(plan.get('created_at')) for plan in option_plans) if value
        )
        row = current.get(key)
        disposition = row.disposition if row else None
        if disposition == DISPOSITION_PURSUE:
            state = 'pursued'
        elif disposition == DISPOSITION_NOT_PURSUE:
            state = 'not_pursued'
        else:
            state = 'open'
        state_source = row.source if row else ('plan_created' if option_plans else 'no_disposition')
        state_since = row.decided_at.isoformat() if row and row.decided_at else (plan_times[0] if plan_times else None)
        # A plan the customer built only to preview or compare is not a
        # pursuit signal; any other plan is.
        committed_plans = [plan for plan in option_plans if plan.get('planning_intent') != 'exploratory']
        if row is None and committed_plans:
            state = 'pursued'
        elif row is None and option_plans:
            state_source = 'exploratory_plan'
        all_rows_archived = bool(rows_by_option.get(key)) and all(
            item.archived_at is not None for item in rows_by_option[key]
        )
        if state == 'open' and (all_rows_archived or session_archived):
            state = 'archived'
            state_source = 'session_archived' if session_archived else 'scorecards_archived'
        counts[state] += 1
        first_times = [card.get('first_scored_at') for card in grouped_cards if card.get('first_scored_at')]
        options.append({
            'option_key': key,
            'option_name': next((card.get('name') for card in grouped_cards if card.get('name')), None),
            'state': state,
            'state_source': state_source,
            'state_since': state_since,
            'still_evaluating': disposition == DISPOSITION_STILL_EVALUATING,
            'history': [{
                'disposition': item.disposition,
                'source': item.source,
                'plan_decision': is_plan_decision_source(item.source),
                'quote': item.user_quote,
                'actor_user_id': item.decided_by_user_id,
                'actor_name': item.decided_by_name,
                'time': item.decided_at.isoformat() if item.decided_at else None,
            } for item in history_by_option.get(key, [])],
            'against_recommendation': bool(
                row is not None and disposition == DISPOSITION_PURSUE and isinstance(row.override_info, dict)
            ),
            'conditions': conditions_by_option.get(key, {}) if state == 'pursued' else {},
            'plan_ids': plan_ids,
            'first_plan_at': plan_times[0] if plan_times else None,
            'first_scored_at': min(first_times) if first_times else None,
        })
    total = len(options)
    return {
        'options': options,
        'reconciliation': {
            **counts,
            'scored_options': total,
            'reconciles': sum(counts.values()) == total,
        },
    }


def _record_option_keys(record):
    payload = record.record if isinstance(record.record, dict) else {}
    return {
        execution_option_key(card) for card in (payload.get('scorecards') or [])
        if isinstance(card, dict) and execution_option_key(card)
    }


def record_decision_signal(
    record, *, kind, content, source, option_key=None, user_quote=None,
    structured=None, actor_user_id=None, occurred_at=None, supersedes_id=None,
):
    kind = str(kind or '').strip().lower()
    source = str(source or '').strip().lower()
    option_key = str(option_key or '').strip() or None
    quote = _clip(user_quote, 4000) or None
    content = _clip(content, 8000)
    structured = structured if isinstance(structured, dict) else {}
    if kind not in DECISION_SIGNAL_KINDS:
        raise ValueError('invalid decision signal kind')
    if source not in DECISION_SIGNAL_SOURCES:
        raise ValueError('invalid decision signal source')
    if option_key and option_key not in _record_option_keys(record):
        raise ValueError('option_key is not part of this decision record')
    if source in {'conversation', 'choice'} and not quote:
        raise ValueError('user_quote is required for conversational and choice signals')
    if not content:
        raise ValueError('content is required')
    for key in ('date', 'review_by', 'due_by'):
        if structured.get(key) and not _iso_datetime(str(structured[key])):
            raise ValueError(f'{key} must be an ISO date')
    if kind == 'deadline' and not structured.get('date'):
        raise ValueError('a deadline needs its date')
    if kind == 'condition':
        status = str(structured.get('status') or 'open').strip().lower()
        if status not in CONDITION_STATUSES:
            raise ValueError('invalid condition status')
        if status != 'open' and source not in {'conversation', 'choice', 'system_event'}:
            raise ValueError('a condition status change needs the customer or a system event as its source')
        structured = {**structured, 'status': status}
    if supersedes_id and DecisionSignal.query.filter_by(
        id=str(supersedes_id), decision_record_id=str(record.id),
    ).first() is None:
        raise ValueError('the superseded signal is not part of this decision record')
    existing = DecisionSignal.query.filter_by(
        decision_record_id=str(record.id), kind=kind, option_key=option_key,
    ).all()
    canonical = json.dumps(structured, sort_keys=True, default=str)
    wanted_supersedes = str(supersedes_id) if supersedes_id else None
    for row in existing:
        # A repeat only when every part matches: two conditions from one quote,
        # or two status changes in one message, are separate records.
        if (
            row.retracted_at is None
            and row.user_quote == quote
            and row.content == content
            and (row.supersedes_id or None) == wanted_supersedes
            and json.dumps(row.structured or {}, sort_keys=True, default=str) == canonical
        ):
            return row, False
    row = DecisionSignal(
        organization_id=record.organization_id,
        attribution_user_id=record.user_id,
        thread_id=str(record.thread_id),
        decision_record_id=str(record.id),
        option_key=option_key,
        kind=kind,
        content=content,
        user_quote=quote,
        structured=structured,
        source=source,
        actor_user_id=str(actor_user_id) if actor_user_id else None,
        occurred_at=occurred_at or datetime.utcnow(),
        supersedes_id=str(supersedes_id) if supersedes_id else None,
    )
    db.session.add(row)
    db.session.commit()
    return row, True


def retract_decision_signal(signal, *, actor_user_id):
    if signal.retracted_at is None:
        signal.retracted_at = datetime.utcnow()
        signal.retracted_by = str(actor_user_id) if actor_user_id else None
        db.session.commit()
    return signal


def current_decision_signals(signals):
    """Signals neither withdrawn nor superseded by a later status."""
    live = [signal for signal in signals if signal.retracted_at is None]
    superseded = {str(signal.supersedes_id) for signal in live if signal.supersedes_id}
    return [signal for signal in live if str(signal.id) not in superseded]


def decision_signals_for(record, option_key=None):
    query = DecisionSignal.query.filter_by(decision_record_id=str(record.id))
    if option_key is not None:
        query = query.filter_by(option_key=str(option_key))
    return query.order_by(DecisionSignal.occurred_at.asc(), DecisionSignal.created_at.asc()).all()


# ─────────────────────────────────────────────────────────────────────────────
# Outcomes and lessons (Phase 6)
#
# OUTCOME is what happened. LESSON is what the organization concluded from what
# happened. They are kept structurally separate on purpose: collapsing them
# into one "retrospective" blob loses the distinction between observation and
# judgement, and it is the judgement that is reusable across future decisions.
#
# Both are HUMAN-AUTHORED. Nothing derives them. A project completing is not a
# successful outcome, and a model's recommendation is not a lesson -- neither
# may ever be written here without a person submitting it.
#
# Both are APPEND-ONLY sequences, which the original implementation already got
# right. A later observation never overwrites an earlier one, so the record
# shows how understanding developed rather than only its latest state.
# ─────────────────────────────────────────────────────────────────────────────

OUTCOME_STATUSES = (
    'achieved', 'partially_achieved', 'not_achieved', 'too_early', 'abandoned',
)


def _entry_id(prefix):
    return f'{prefix}_{uuid.uuid4().hex[:12]}'


def _actor_name(actor):
    return str(getattr(actor, 'name', None) or getattr(actor, 'email', None) or '').strip() or None


def _evidence_refs(value):
    """Stable ids only. Never the source documents themselves."""
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:24]:
        ref = str(item or '').strip()
        if ref:
            out.append(ref[:128])
    return out


def _metrics(value):
    """User-supplied measurements, kept as given. Nothing is computed here."""
    if not isinstance(value, list):
        return []
    out = []
    for item in value[:24]:
        if not isinstance(item, dict):
            continue
        label = str(item.get('label') or '').strip()
        if not label:
            continue
        out.append({
            'label': label[:120],
            'value': str(item.get('value') or '').strip()[:120] or None,
            'expected': str(item.get('expected') or '').strip()[:120] or None,
            'unit': str(item.get('unit') or '').strip()[:32] or None,
        })
    return out


OUTCOME_SOURCES = frozenset({'manual', 'conversation', 'choice'})


def _provenance(source, user_quote, objective_met_quote=None):
    """Where a human-authored outcome or lesson came from. Never derived."""
    normalized = str(source or 'manual').strip().lower()
    if normalized not in OUTCOME_SOURCES:
        raise ValueError(f'source must be one of {sorted(OUTCOME_SOURCES)}')
    quote = _clip(user_quote, 4000) or None
    if normalized != 'manual' and not quote:
        raise ValueError('a verified user quote is required for conversational entries')
    out = {'source': normalized}
    if quote:
        out['user_quote'] = quote
    met_quote = _clip(objective_met_quote, 4000) or None
    if met_quote:
        out['objective_met_quote'] = met_quote
    return out


def append_outcome(record, summary, extra=None, actor=None, *, source='manual',
                   user_quote=None, objective_met_quote=None):
    """Record WHAT HAPPENED after a decision. Append-only.

    `objective_met` is captured only when the human states it. It is never
    inferred from execution completing, from a metric moving, or from the
    decision having been made at all. Conversational entries carry the exact
    customer quote; a conversational `objective_met` needs its own quote.
    """
    extra = extra if isinstance(extra, dict) else {}
    provenance = _provenance(source, user_quote, objective_met_quote)

    status = str(extra.get('status') or '').strip().lower() or None
    if status and status not in OUTCOME_STATUSES:
        raise ValueError(f'status must be one of {OUTCOME_STATUSES}')

    objective_met = extra.get('objective_met')
    if objective_met is not None and not isinstance(objective_met, bool):
        objective_met = None
    if provenance['source'] != 'manual' and 'objective_met_quote' not in provenance:
        objective_met = None

    entry = {
        'id': _entry_id('out'),
        'summary': _clip(summary, 4000),
        'status': status,
        'observed_result': _clip(extra.get('observed_result'), 4000) or None,
        'expected_result': _clip(extra.get('expected_result'), 4000) or None,
        'metrics': _metrics(extra.get('metrics')),
        'evidence_refs': _evidence_refs(extra.get('evidence_refs')),
        'objective_met': objective_met,
        'recorded_by_user_id': str(getattr(actor, 'id', '') or '') or None,
        # Name snapshot, so attribution survives the author leaving.
        'recorded_by_name': _actor_name(actor),
        'recorded_at': datetime.utcnow().isoformat(),
        'outcome_date': _clip(extra.get('outcome_date'), 64) or None,
        **provenance,
    }
    # Fields the original implementation carried; kept for older readers.
    if 'went_with_recommendation' in extra:
        entry['went_with_recommendation'] = extra['went_with_recommendation']
    if 'sentiment' in extra:
        entry['sentiment'] = extra['sentiment']

    outcomes = list(record.outcomes or [])
    outcomes.append(entry)
    record.outcomes = outcomes
    flag_modified(record, 'outcomes')

    # Option outcomes belong to the exact decision version. The parent record
    # still advances its lifecycle so session-level memory can find completed
    # learning without detaching the observation from its option.
    if isinstance(record, DecisionRecord):
        if record.status in ('in_analysis', 'recorded', 'decided'):
            record.status = 'outcome_recorded'
        record.outcome_recorded_at = datetime.utcnow()
    else:
        parent = DecisionRecord.query.get(record.decision_record_id)
        if parent is not None:
            if parent.status in ('in_analysis', 'recorded', 'decided'):
                parent.status = 'outcome_recorded'
            parent.outcome_recorded_at = datetime.utcnow()
            parent.updated_at = datetime.utcnow()
    record.updated_at = datetime.utcnow()
    db.session.commit()
    return record


def append_lesson(record, lesson, extra=None, actor=None, *, source='manual', user_quote=None):
    """Record WHAT THE ORGANIZATION LEARNED. Append-only.

    A lesson may be added long after the outcome, when more is known, and may
    optionally cite the outcome it came from.
    """
    extra = extra if isinstance(extra, dict) else {}
    provenance = _provenance(source, user_quote)

    outcome_id = str(extra.get('outcome_id') or '').strip() or None
    if outcome_id:
        known = {
            str(o.get('id')) for o in (record.outcomes or []) if isinstance(o, dict)
        }
        if outcome_id not in known:
            raise ValueError('outcome_id does not belong to this decision record')

    entry = {
        'id': _entry_id('les'),
        'lesson': _clip(lesson, 4000),
        'outcome_id': outcome_id,
        'evidence_refs': _evidence_refs(extra.get('evidence_refs')),
        'recorded_by_user_id': str(getattr(actor, 'id', '') or '') or None,
        'recorded_by_name': _actor_name(actor),
        'recorded_at': datetime.utcnow().isoformat(),
        **provenance,
    }

    lessons = list(record.lessons_learned or [])
    lessons.append(entry)
    record.lessons_learned = lessons
    flag_modified(record, 'lessons_learned')
    record.updated_at = datetime.utcnow()
    db.session.commit()
    return record


def _exposure_snapshot(record, kind, option_name, target_key):
    """Resolve an exposure from the server-owned Decision Record."""
    payload = record.record if isinstance(record.record, dict) else {}
    cards = payload.get('scorecards') if isinstance(payload.get('scorecards'), list) else []
    card = next((item for item in cards if isinstance(item, dict) and (
        str(item.get('id') or '') == str(option_name or '')
        or str(item.get('name') or '') == str(option_name or '')
    )), None)
    if not card:
        raise LookupError('The selected option is not present in the Decision Record')

    if kind == 'criterion':
        profile = card.get('evidence_profile') if isinstance(card.get('evidence_profile'), dict) else {}
        criteria = profile.get('criteria') if isinstance(profile.get('criteria'), list) else []
        item = next((entry for entry in criteria if isinstance(entry, dict)
                     and str(entry.get('key') or '') == str(target_key or '')), None)
        if not item:
            raise LookupError('The selected criterion exposure is not present in the Decision Record')
        if not item.get('swing') and item.get('evidenced') is not False:
            raise ValueError('Only an unresolved criterion exposure can be accepted')
        return {
            'kind': kind,
            'option_id': card.get('id'),
            'option_name': card.get('name'),
            'target_key': item.get('key'),
            'target_label': item.get('label') or item.get('key'),
            'confidence': item.get('confidence'),
            'weight': item.get('weight'),
            'score': item.get('score'),
            'exposure_points': item.get('swing'),
            'severity': item.get('severity'),
            'what_would_improve': item.get('resolution'),
        }

    if kind == 'risk':
        risks = card.get('top_risks') if isinstance(card.get('top_risks'), list) else []
        item = next((entry for entry in risks if isinstance(entry, dict)
                     and str(entry.get('id') or '') == str(target_key or '')), None)
        if not item:
            raise LookupError('The selected residual risk is not present in the Decision Record')
        if not item.get('residual_risk'):
            raise ValueError('Only a risk with a recorded residual level can be accepted')
        return {
            'kind': kind,
            'option_id': card.get('id'),
            'option_name': card.get('name'),
            'target_key': item.get('id'),
            'target_label': item.get('risk') or 'Recorded risk',
            'likelihood': item.get('probability'),
            'impact': item.get('impact_dollars') or item.get('impact'),
            'mitigation': item.get('mitigation'),
            'residual_risk': item.get('residual_risk'),
        }

    raise ValueError('exposure kind must be criterion or risk')


def accept_exposure(record, user, *, kind, option_name, target_key, note=None):
    """Append an explicit, attributable acceptance of the current exposure."""
    snapshot = _exposure_snapshot(record, kind, option_name, target_key)
    fingerprint = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(',', ':'), default=str).encode('utf-8')
    ).hexdigest()
    entries = list(record.accepted_exposures or [])
    existing = next((entry for entry in entries
                     if isinstance(entry, dict) and entry.get('fingerprint') == fingerprint), None)
    if existing:
        return existing, False

    entry = {
        'id': str(uuid.uuid4()),
        'fingerprint': fingerprint,
        'accepted_at': datetime.utcnow().isoformat(),
        'accepted_by': {
            'user_id': str(user.id),
            'name': _clip(getattr(user, 'name', ''), 255),
            'email': _clip(getattr(user, 'email', ''), 255),
        },
        'note': _clip(note, 1000) or None,
        'exposure': snapshot,
    }
    entries.append(entry)
    record.accepted_exposures = entries
    flag_modified(record, 'accepted_exposures')
    record.updated_at = datetime.utcnow()
    db.session.commit()
    return entry, True


def latest_outcome(record):
    """The most recent observation, or None. Earlier ones are still there."""
    outcomes = record.outcomes if isinstance(record.outcomes, list) else []
    entries = [o for o in outcomes if isinstance(o, dict)]
    return entries[-1] if entries else None


def set_library_consent(record, level):
    """Ring 2 custody transition — an explicit, timestamped act (Art. 21)."""
    level = str(level or '').strip().lower()
    if level not in LIBRARY_CONSENT_LEVELS:
        raise ValueError(f'library consent must be one of {LIBRARY_CONSENT_LEVELS}')
    record.library_consent = level
    record.library_consented_at = datetime.utcnow() if level != 'none' else None
    record.updated_at = datetime.utcnow()
    db.session.commit()
    return record


def set_status(record, status):
    status = str(status or '').strip().lower()
    if status not in DECISION_RECORD_STATUSES:
        raise ValueError(f'status must be one of {DECISION_RECORD_STATUSES}')
    record.status = status
    record.updated_at = datetime.utcnow()
    db.session.commit()
    return record


# ─────────────────────────────────────────────────────────────────────────────
# Supersession and current state (Phase 5)
#
# REFRESH IS NOT SUPERSESSION. The distinction is the whole point of this
# section, so it is worth stating plainly:
#
#   * REFRESH -- create_or_refresh_record() on the SAME thread. Re-scoring a
#     decision updates the one canonical record: the analysis improved, the
#     decision did not change. Human-owned fields are never touched. This
#     happens automatically, on every completed score.
#
#   * SUPERSESSION -- a DIFFERENT record, representing a NEW decision, is
#     explicitly declared to replace an earlier one. This never happens
#     automatically. A model producing a different recommendation is not an
#     organization changing its mind, and treating it as one would fabricate
#     institutional history. It requires a deliberate human action through
#     supersede_record().
# ─────────────────────────────────────────────────────────────────────────────

CURRENT = 'current'
SUPERSEDED = 'superseded'
UNKNOWN = 'unknown'

# How deep a supersession chain may be walked. Guards against a cycle that
# predates the cycle check, and against pathological chains.
MAX_CHAIN_DEPTH = 50


def successor_of(record):
    """The record that supersedes this one, if any.

    The reverse of `supersedes_id`, resolved by query rather than stored, so
    the two directions cannot disagree.
    """
    if record is None:
        return None
    return DecisionRecord.query.filter_by(supersedes_id=str(record.id)).first()


def current_state(record):
    """Is this record the organization's CURRENT position, or history?

    Three states, and the third one matters:

      * SUPERSEDED -- something explicitly replaced it. Definitive.
      * CURRENT    -- nothing replaced it AND a human recorded a decision on
                      it. Definitive: a person affirmed this is the
                      organization's position.
      * UNKNOWN    -- nothing replaced it and no human ever decided. This is
                      analysis that was recorded, not a decision that was
                      taken.

    That third state is why current-ness is not simply "has no successor".
    Every record that exists today has no successor and no human decision;
    calling them all "current" would assert an organizational position nobody
    ever took. Recency is likewise not evidence: a later analysis is not
    automatically a new decision.
    """
    if record is None:
        return UNKNOWN
    if successor_of(record) is not None:
        return SUPERSEDED
    if record.final_decision or current_option_decisions(record):
        return CURRENT
    return UNKNOWN


def _would_create_cycle(new_record, prior_record):
    """True if pointing new_record at prior_record closes a loop."""
    seen = {str(new_record.id)}
    cursor = prior_record
    depth = 0
    while cursor is not None and depth < MAX_CHAIN_DEPTH:
        cid = str(cursor.id)
        if cid in seen:
            return True
        seen.add(cid)
        cursor = (
            DecisionRecord.query.get(cursor.supersedes_id)
            if cursor.supersedes_id else None
        )
        depth += 1
    return False


def supersede_record(new_record, prior_record, actor):
    """Declare that `new_record` replaces `prior_record`.

    Never called automatically. Validates, in order:

      * both records readable by the actor (so supersession cannot be used to
        probe for records they cannot see);
      * write permission on the superseding record;
      * same organization -- cross-organization supersession is impossible,
        not merely discouraged;
      * not itself, and no cycle.

    The prior record is left completely intact: its narrative, evidence and
    human decision all remain readable. Supersession adds a pointer; it never
    deletes or rewrites history.
    """
    if new_record is None or prior_record is None:
        raise LookupError('Decision record not found')

    if str(new_record.id) == str(prior_record.id):
        raise ValueError('A decision record cannot supersede itself')

    if not can_read_record(new_record, actor) or not can_read_record(prior_record, actor):
        # Deliberately LookupError, not a permission error: a caller must not
        # learn that an unreadable record exists by trying to supersede it.
        raise LookupError('Decision record not found')

    if not can_write_record(new_record, actor):
        raise PermissionError('Your role on this project is read-only')

    if str(new_record.organization_id or '') != str(prior_record.organization_id or ''):
        raise ValueError(
            'A decision record can only supersede one owned by the same organization'
        )

    if _would_create_cycle(new_record, prior_record):
        raise ValueError('That supersession would create a cycle')

    existing = successor_of(prior_record)
    if existing is not None and str(existing.id) != str(new_record.id):
        raise ValueError(
            'That decision has already been superseded by another record'
        )

    new_record.supersedes_id = str(prior_record.id)
    new_record.superseded_at = datetime.utcnow()
    new_record.updated_at = datetime.utcnow()
    db.session.commit()
    return new_record


def clear_supersession(record):
    """Undo a supersession link. History is restored, nothing is destroyed."""
    record.supersedes_id = None
    record.superseded_at = None
    record.updated_at = datetime.utcnow()
    db.session.commit()
    return record


def supersession_chain(record, actor, *, max_depth=MAX_CHAIN_DEPTH):
    """Relationship metadata for the chain around one record.

    Returns lightweight links -- ids, titles, timestamps, state -- never full
    payloads. Enough to explain "A was superseded by B, which was superseded
    by C" without loading three records' worth of narrative.

    A link the actor may not read is REDACTED rather than omitted: the chain
    stays honest about being incomplete without disclosing which record it is
    or what it said.
    """
    def _link(item):
        if item is None:
            return None
        if not can_read_record(item, actor):
            return {
                'accessible': False,
                'id': None,
                'title': None,
                'note': 'A related decision exists but is not visible to you',
            }
        return {
            'accessible': True,
            'id': item.id,
            'title': item.title,
            'status': item.status,
            'current_state': current_state(item),
            'human_decision_recorded': bool(
                item.final_decision or current_option_decisions(item)
            ),
            'created_at': item.created_at.isoformat() if item.created_at else None,
            'superseded_at': item.superseded_at.isoformat() if item.superseded_at else None,
        }

    predecessors = []
    cursor = DecisionRecord.query.get(record.supersedes_id) if record.supersedes_id else None
    seen = {str(record.id)}
    while cursor is not None and len(predecessors) < max_depth:
        if str(cursor.id) in seen:
            break
        seen.add(str(cursor.id))
        predecessors.append(_link(cursor))
        cursor = (
            DecisionRecord.query.get(cursor.supersedes_id)
            if cursor.supersedes_id else None
        )

    successors = []
    cursor = successor_of(record)
    while cursor is not None and len(successors) < max_depth:
        if str(cursor.id) in seen:
            break
        seen.add(str(cursor.id))
        successors.append(_link(cursor))
        cursor = successor_of(cursor)

    return {
        'record_id': record.id,
        'current_state': current_state(record),
        # Oldest first, so the chain reads forwards.
        'supersedes': list(reversed(predecessors)),
        'superseded_by': successors,
    }
