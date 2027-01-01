"""Canonical decision-state identity shared by every scoring entry path.

Language is evidence presented to the extraction/judgment layer.  It is not a
decision identity.  Only validated facts, evidence classifications,
assumptions, option name, human-approved rubric structure, objective, gates,
and Decision Kit configuration can change the identity used for scoring reuse.
"""

import hashlib
import json
import re
import uuid


SCORING_STATE_SCHEMA_VERSION = 3
OPTION_IDENTITY_SCHEMA_VERSION = 3  # the first whose fingerprint includes the option scored
SCORING_METHODOLOGY_KEY = "jaspen-evidence-weighted-score"
SCORING_METHODOLOGY_VERSION = "3"  # 3: the judge reads all of the user's words, not only saved facts


def _plain(value):
    """Return stable JSON data without timestamps or presentation-only fields."""
    if isinstance(value, dict):
        return {
            str(key): _plain(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if key not in {
                "created_at", "updated_at", "approved_by_user_at", "presented_at",
                "evidence", "rationale", "basis", "label", "description",
            }
        }
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def stable_option_identity(option_key=None, option_name=None):
    """Prefer the persisted option key; derive a stable key only at creation."""
    explicit = str(option_key or "").strip()
    if explicit:
        return explicit
    normalized = re.sub(r"[^a-z0-9]+", "-", str(option_name or "").lower()).strip("-")
    return normalized or "option"


def _option_alias(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold().replace("&", " and ")).strip()


def _option_registry(session):
    if not isinstance(session, dict):
        return {}, {}
    registry = session.get("option_registry") if isinstance(session.get("option_registry"), dict) else {}
    aliases = session.get("option_aliases") if isinstance(session.get("option_aliases"), dict) else {}
    session["option_registry"] = registry
    session["option_aliases"] = aliases
    return registry, aliases


def registered_option_key(session, display_name):
    """Return the key already registered for this exact normalized name."""
    registry, aliases = _option_registry(session)
    alias = _option_alias(display_name)
    key = str(aliases.get(alias) or "").strip() if alias else ""
    if key in registry:
        return key
    if not alias:
        return None
    for candidate_key, item in registry.items():
        if not isinstance(item, dict):
            continue
        registered_aliases = {
            _option_alias(value)
            for value in [item.get("display_name"), *(item.get("aliases") or [])]
            if _option_alias(value)
        }
        if alias in registered_aliases:
            return str(candidate_key)
    return None


def option_name_matches_key(session, option_key, display_name):
    """Prove that a caller-supplied name belongs to an existing option key."""
    key = str(option_key or "").strip()
    return bool(key and registered_option_key(session, display_name) == key)


def register_option(session, display_name, *, authoritative_key=None, status="pending"):
    """Create or update a code-owned option identity in one decision session."""
    registry, aliases = _option_registry(session)
    alias = _option_alias(display_name)
    key = str(authoritative_key or "").strip()
    if not key and alias:
        key = str(aliases.get(alias) or "").strip()
    if not key:
        key = f"opt_{uuid.uuid4().hex}"
    current = registry.get(key) if isinstance(registry.get(key), dict) else {}
    known_aliases = list(current.get("aliases") or [])
    if alias and alias not in known_aliases:
        known_aliases.append(alias)
    registry[key] = {
        **current,
        "option_key": key,
        "display_name": str(display_name or current.get("display_name") or "").strip(),
        "aliases": known_aliases,
        "status": "scored" if current.get("status") == "scored" else status,
    }
    for known in known_aliases:
        aliases[known] = key
    return key


def resolve_option_key(session, display_name, *, authoritative_key=None, allow_single_pending=False):
    """Resolve identity without trusting a model-generated name or key.

    ``authoritative_key`` may come only from a persisted scorecard/queue. For a
    first single-option score, one pending fact record may acquire an additional
    display alias; this covers harmless model title expansion without merging
    already-scored or multi-option decisions.
    """
    registry, aliases = _option_registry(session)
    if authoritative_key:
        return register_option(session, display_name, authoritative_key=authoritative_key)
    alias = _option_alias(display_name)
    if alias and aliases.get(alias) in registry:
        return register_option(session, display_name, authoritative_key=aliases[alias])
    if allow_single_pending:
        pending = [
            key for key, item in registry.items()
            if isinstance(item, dict) and item.get("status") != "scored"
        ]
        if len(pending) == 1:
            return register_option(session, display_name, authoritative_key=pending[0])
    return register_option(session, display_name)


def mark_option_scored(session, option_key, display_name=None):
    registry, _aliases = _option_registry(session)
    key = str(option_key or "").strip()
    if key:
        register_option(session, display_name or (registry.get(key) or {}).get("display_name"), authoritative_key=key)
        registry[key]["status"] = "scored"
        if not registry[key].get("first_scored_at"):
            try:
                from .models import Scorecard
                thread_id = str(session.get("session_id") or "").strip()
                # This project's rows only: the id is unique per organization.
                candidates = []
                if thread_id:
                    query = Scorecard.query.filter_by(thread_id=thread_id)
                    if session.get("organization_id"):
                        query = query.filter_by(organization_id=str(session["organization_id"]))
                    elif session.get("user_id"):
                        query = query.filter(
                            Scorecard.organization_id.is_(None),
                            Scorecard.user_id == str(session["user_id"]),
                        )
                    else:
                        query = None
                    candidates = query.order_by(
                        Scorecard.created_at.asc(), Scorecard.id.asc(),
                    ).all() if query is not None else []
                row = next((
                    item for item in candidates
                    if str((item.data or {}).get("option_key") or f"scorecard:{item.id}") == key
                ), None)
                if row is not None and row.created_at:
                    registry[key]["first_scored_at"] = row.created_at.isoformat()
                    registry[key]["first_scored_source"] = "scorecard.created_at"
            except Exception:
                # The durable DecisionRecord refresh performs the same derivation;
                # scoring must never fail because this denormalized copy cannot.
                pass


def option_attributes(session, option_key, display_name=None):
    if not isinstance(session, dict):
        return {}
    by_key = session.get("option_attributes_by_key") if isinstance(session.get("option_attributes_by_key"), dict) else {}
    found = by_key.get(str(option_key or ""))
    if isinstance(found, dict):
        return found
    legacy = session.get("option_attributes") if isinstance(session.get("option_attributes"), dict) else {}
    if not display_name:
        return {}
    return (
        legacy.get(stable_option_identity(None, display_name))
        or legacy.get(_option_alias(display_name))
        or {}
    )


def store_option_attributes(session, option_key, attributes, display_name=None):
    if not isinstance(session, dict) or not option_key:
        return
    by_key = session.get("option_attributes_by_key") if isinstance(session.get("option_attributes_by_key"), dict) else {}
    current = by_key.get(str(option_key)) if isinstance(by_key.get(str(option_key)), dict) else {}
    history_by_key = session.get("option_attribute_history_by_key") if isinstance(session.get("option_attribute_history_by_key"), dict) else {}
    option_history = history_by_key.get(str(option_key)) if isinstance(history_by_key.get(str(option_key)), list) else []
    for field, replacement in (attributes or {}).items():
        previous = current.get(field)
        if not isinstance(previous, dict) or previous == replacement:
            continue
        previous_material = {
            key: value for key, value in previous.items()
            if key not in {"created_at", "updated_at", "superseded_at"}
        }
        replacement_material = {
            key: value for key, value in (replacement if isinstance(replacement, dict) else {"value": replacement}).items()
            if key not in {"created_at", "updated_at", "superseded_at"}
        }
        if previous_material != replacement_material:
            option_history.append({"field": str(field), "previous": dict(previous)})
    if option_history:
        history_by_key[str(option_key)] = option_history
        session["option_attribute_history_by_key"] = history_by_key
    by_key[str(option_key)] = {**current, **(attributes or {})}
    session["option_attributes_by_key"] = by_key
    # Keep the old name index readable during migration, but canonical reads use
    # option_key. This can be removed after stored sessions have been backfilled.
    if display_name:
        legacy = session.get("option_attributes") if isinstance(session.get("option_attributes"), dict) else {}
        legacy[stable_option_identity(None, display_name)] = dict(by_key[str(option_key)])
        legacy[_option_alias(display_name)] = dict(by_key[str(option_key)])
        session["option_attributes"] = legacy


def migrate_attribute_mapping(attributes, *, kit=None):
    """Return a copy with only schema-proven aliases collapsed."""
    from .decision_facts import canonical_field_key

    current = dict(attributes or {})
    for field in list(current):
        canonical = canonical_field_key(field, kit)
        if not canonical or canonical == field:
            continue
        alias_entry = current.pop(field)
        current.setdefault(canonical, alias_entry)
    return current


def migrate_option_attribute_keys(session, option_key, *, kit=None, display_name=None):
    """Collapse schema-proven aliases without touching unrelated facts."""
    if not isinstance(session, dict) or not option_key:
        return {}
    from .decision_facts import canonical_field_key

    by_key = session.get("option_attributes_by_key") if isinstance(session.get("option_attributes_by_key"), dict) else {}
    current = dict(by_key.get(str(option_key)) or {})
    if not current:
        return current
    history_by_key = session.get("option_attribute_history_by_key") if isinstance(session.get("option_attribute_history_by_key"), dict) else {}
    option_history = list(history_by_key.get(str(option_key)) or [])
    changed = False
    for field in list(current):
        canonical = canonical_field_key(field, kit)
        if not canonical or canonical == field:
            continue
        alias_entry = current.pop(field)
        existing = current.get(canonical)
        if isinstance(existing, dict) and existing != alias_entry:
            option_history.append({"field": canonical, "previous": dict(alias_entry), "migrated_from": field})
        else:
            current[canonical] = alias_entry
        changed = True
    if not changed:
        return current
    by_key[str(option_key)] = current
    session["option_attributes_by_key"] = by_key
    if option_history:
        history_by_key[str(option_key)] = option_history
        session["option_attribute_history_by_key"] = history_by_key
    if display_name:
        legacy = session.get("option_attributes") if isinstance(session.get("option_attributes"), dict) else {}
        legacy[stable_option_identity(None, display_name)] = dict(current)
        legacy[_option_alias(display_name)] = dict(current)
        session["option_attributes"] = legacy
    return current


def rubric_identity(rubric):
    criteria = []
    for item in ((rubric or {}).get("criteria") or []):
        if not isinstance(item, dict) or not item.get("key"):
            continue
        criteria.append({
            key: _plain(item.get(key))
            for key in (
                "key", "label", "description", "weight", "is_risk", "group", "gate", "gate_rule",
                "option_key", "scope", "fact_key", "pass_value", "status_values", "evidence_fields",
            )
            if item.get(key) is not None
        })
    criteria.sort(key=lambda item: str(item.get("key") or ""))
    return {
        "status": "approved" if rubric_is_approved(rubric) else "proposed",
        "scoring_authorized": rubric_is_scoring_authorized(rubric),
        "criteria": criteria,
    }


def rubric_is_approved(rubric):
    if not isinstance(rubric, dict):
        return False
    status = str(rubric.get("approval_status") or rubric.get("status") or "").strip().lower()
    if status:
        return status == "approved"
    # Read legacy records without allowing new code to infer approval from time.
    return bool(rubric.get("approved_by_user_at"))


def rubric_is_scoring_authorized(rubric):
    """True when criteria may be scored without mislabeling user ownership."""
    if rubric_is_approved(rubric):
        return True
    return bool(
        isinstance(rubric, dict)
        and str(rubric.get("approval_status") or "").strip().lower() == "proposed"
        and rubric.get("scoring_authorized_by") == "explicit_score_request"
    )


def canonical_decision_state(
    *, option_key=None, option_name=None, attributes=None, rubric=None,
    objective="balanced", gates=None, decision_kit=None,
    decision_kit_version=None, canonical_evidence=None,
    methodology_key=SCORING_METHODOLOGY_KEY,
    methodology_version=SCORING_METHODOLOGY_VERSION,
    model_tier=None, evidence_corpus=None, user_text=None,
):
    """What a score depends on. ``evidence_corpus`` is the user's text the judge reads.

    ``user_text`` is that text's identity as a stored card recorded it, for
    comparing the card with itself after the conversation has moved on.
    """
    facts = {}
    assumptions = []
    for key, raw in sorted((attributes or {}).items()):
        if not isinstance(raw, dict):
            raw = {"value": raw}
        entry = {
            "value": _plain(raw.get("value")),
            "source": str(raw.get("source") or "").lower() or None,
            "unit": raw.get("unit"),
            "source_id": raw.get("source_id"),
            "locator": raw.get("locator"),
            "verification": raw.get("verification") or raw.get("verification_status"),
        }
        if entry["source"] == "assumed":
            entry["assumption"] = _plain(raw.get("assumption") or {})
            assumptions.append({"field": str(key), **entry["assumption"]})
        facts[str(key)] = entry

    evidence = []
    for item in canonical_evidence or []:
        if not isinstance(item, dict):
            continue
        # Evidence wording is presentation. Identity is the verified binding
        # and provenance that made it admissible for this scoring state.
        evidence.append(_plain({
            key: item.get(key) for key in (
                "fact_key", "gate_key", "source", "source_classification",
                "verification", "verification_status", "provenance",
                "source_id", "locator",
            ) if item.get(key) is not None
        }))
    evidence.sort(key=lambda item: json.dumps(item, sort_keys=True, default=str))

    gate_defs = []
    for item in gates or []:
        if not isinstance(item, dict) or not item.get("key") or not item.get("gate"):
            continue
        gate_defs.append(_plain({
            key: item.get(key) for key in (
                "key", "gate_rule", "option_key", "scope", "fact_key", "pass_value",
                "status_values", "evidence_fields",
            ) if item.get(key) is not None
        }))
    gate_defs.sort(key=lambda item: str(item.get("key") or ""))

    name = str(option_name or "").strip()
    explicit_key = str(option_key or "").strip()
    option_identity = (
        {"name": name} if name else
        {"key": explicit_key} if explicit_key else None
    )
    if evidence_corpus is not None:
        material = " ".join(str(evidence_corpus).split())
        documents = getattr(evidence_corpus, "documents", [])
        if documents:
            material += json.dumps(documents, sort_keys=True, ensure_ascii=False)
        user_text = hashlib.sha256(material.encode()).hexdigest()
    return {
        "schema_version": SCORING_STATE_SCHEMA_VERSION,
        "option_identity": option_identity,
        # Absent on cards scored before the judge's text was part of the match.
        **({"user_text": user_text} if user_text else {}),
        "facts": facts,
        "evidence": evidence,
        "assumptions": assumptions,
        "rubric": rubric_identity(rubric),
        "objective": str(objective or "balanced"),
        "gates": gate_defs,
        "decision_kit": {
            "key": decision_kit,
            "version": decision_kit_version,
        },
        "methodology": {
            "key": methodology_key,
            "version": methodology_version,
            "model_tier": str(model_tier or "default"),
        },
    }


def decision_state_fingerprint(state):
    # Named options match across threads; their local record keys can differ.
    # Earlier fingerprints omitted option identity, so they cannot establish
    # that a stored judgment was made for this option. They still compare for
    # the same stored card.
    material_state = dict(state or {})
    if int(material_state.get("schema_version") or 0) < OPTION_IDENTITY_SCHEMA_VERSION:
        material_state.pop("option_identity", None)
    identity = material_state.get("option_identity")
    if isinstance(identity, dict) and identity.get("name"):
        material_state["option_identity"] = {"name": " ".join(identity["name"].casefold().split())}
    encoded = json.dumps(material_state, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def scorecard_scoring_name(card):
    """Read the full name judged at scoring time, including after reload."""
    state = card.get("decision_state")
    identity = state.get("option_identity") if isinstance(state, dict) else None
    return identity.get("name") if isinstance(identity, dict) else None


def state_is_reusable(state):
    """Avoid caching judgments that still depend only on unnormalized prose."""
    base = bool(
        isinstance(state, dict)
        and (
            rubric_is_approved(state.get("rubric"))
            or bool((state.get("rubric") or {}).get("scoring_authorized"))
        )
        and state.get("option_identity")
        and (state.get("facts") or state.get("evidence"))
    )
    if not base:
        return False
    facts = state.get("facts") or {}
    evidence = state.get("evidence") or []
    gate_definitions = list(state.get("gates") or [])
    kit_state = state.get("decision_kit") if isinstance(state.get("decision_kit"), dict) else {}
    kit_key = kit_state.get("key")
    if kit_key:
        from .decision_kits import get_decision_kit
        kit = get_decision_kit(kit_key, kit_state.get("version"))
        configured = {
            str(item.get("key") or ""): item
            for item in (kit.get("gate_suggestions") or [])
            if isinstance(item, dict) and item.get("key")
        }
        gate_definitions = [
            {**configured.get(str(gate.get("key") or ""), {}), **gate}
            if isinstance(gate, dict) else gate
            for gate in gate_definitions
        ]
    for gate in gate_definitions:
        fact_key = str(gate.get("fact_key") or "")
        has_fact = bool(fact_key and isinstance(facts.get(fact_key), dict))
        has_claim = any(
            isinstance(item, dict) and str(item.get("gate_key") or "") == str(gate.get("key") or "")
            for item in evidence
        )
        if not has_fact and not has_claim:
            return False
    return True
