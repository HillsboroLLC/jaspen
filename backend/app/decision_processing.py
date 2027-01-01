"""Apply Decision Kit mechanics to canonical scorecard payloads."""

import hashlib
import json
import re
from datetime import date, datetime, timezone

from .decision_kits import get_decision_kit
from .decision_metrics import calculate_metrics
from .decision_recommendation import recommend
from .evidence_references import document_reference


def _quote_in_corpus(quote, corpus):
    quote = " ".join(str(quote or "").split()).lower()
    corpus = " ".join(str(corpus or "").split()).lower()
    return bool(quote and quote in corpus)


def _grounded_gate_evidence(item, corpus):
    """Verify a judge's citations without interpreting their language."""
    if corpus is None:
        # Read-time hydration has no copy of the original evidence corpus. The
        # stored gate evidence was already verified before persistence; retain
        # that assessment instead of testing it against an artificial empty
        # corpus and silently demoting pass/fail to unknown.
        return [
            str(value).strip() for value in ((item or {}).get("evidence") or [])
            if str(value).strip()
        ]
    grounded = []
    for value in (item or {}).get("evidence") or []:
        if _quote_in_corpus(value, str(corpus)):
            grounded.append(str(value).strip())
        else:
            reference = document_reference(value, getattr(corpus, "documents", []), min_chars=1)
            if reference:
                grounded.append(reference["excerpt"])
    return grounded


def _structured_gate_result(definition, attributes):
    """Resolve an explicitly configured typed fact without reading prose."""
    fact_key = str((definition or {}).get("fact_key") or "").strip()
    if not fact_key:
        return None
    entry = (attributes or {}).get(fact_key)
    if not isinstance(entry, dict) or entry.get("value") is None:
        return None
    source = str(entry.get("source") or "").lower()
    if source == "assumed":
        return None
    value = entry.get("value")
    resolver = str(definition.get("resolver") or "").strip().lower()
    if resolver == "future_date":
        try:
            value_date = date.fromisoformat(str(value))
        except (TypeError, ValueError):
            status = "unknown"
        else:
            today = datetime.now(timezone.utc).date()
            status = "pass" if value_date > today else ("fail" if value_date < today else "unknown")
        return {
            "status": status,
            "evidence": [str(entry.get("evidence"))] if entry.get("evidence") else [],
            "confidence": "medium" if source == "user" else "high",
            "source": source or "user",
            "basis": f"Resolved from canonical fact {fact_key}.",
        }
    status_values = definition.get("status_values") if isinstance(definition.get("status_values"), dict) else {}
    if status_values:
        status = str(status_values.get(str(value).strip().lower()) or "unknown").lower()
        if status not in {"pass", "fail", "unknown"}:
            status = "unknown"
    else:
        expected = definition.get("pass_value", True)
        status = "pass" if value == expected else "fail"
    return {
        "status": status,
        "evidence": [str(entry.get("evidence"))] if entry.get("evidence") else [],
        "confidence": "medium" if source == "user" else "high",
        "source": source or "user",
        "basis": f"Resolved from canonical fact {fact_key}.",
    }


def rubric_with_kit_gate_config(rubric, kit):
    """Attach Decision Kit evidence bindings to matching approved gates."""
    if not isinstance(rubric, dict) or not isinstance(rubric.get("criteria"), list):
        return rubric
    suggestions = {
        str(item.get("key") or ""): item
        for item in ((kit or {}).get("gate_suggestions") or [])
        if isinstance(item, dict) and item.get("key")
    }
    criteria = []
    for item in rubric["criteria"]:
        if not isinstance(item, dict) or not item.get("gate"):
            criteria.append(item)
            continue
        configured = suggestions.get(str(item.get("key") or ""))
        criteria.append({**configured, **item} if configured else item)
    return {**rubric, "criteria": criteria}


def _gate_applies(item, option_key=None, option_name=None):
    explicit = str((item or {}).get("option_key") or "").strip()
    if explicit:
        return explicit == str(option_key or "").strip()
    scope = str(
        (item or {}).get("option_scope")
        or (item or {}).get("scope")
        or (item or {}).get("applies_to")
        or (item or {}).get("option")
        or ""
    ).strip()
    if not scope:
        descriptive = " ".join(str((item or {}).get(key) or "") for key in ("label", "gate_rule", "description", "rule"))
        scoped_match = re.search(r"\b(option\s+[A-Za-z0-9_-]+\s+only)\b", descriptive, re.I)
        scope = scoped_match.group(1) if scoped_match else ""
    if not scope:
        return True
    normalize = lambda value: re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()
    target, scoped = normalize(option_name or option_key), normalize(scope)
    for prefix in ("option ", "opt "):
        if target.startswith(prefix): target = target[len(prefix):]
        if scoped.startswith(prefix): scoped = scoped[len(prefix):]
    scoped = re.sub(r"\s+only$", "", scoped).strip()
    target_words, scoped_words = target.split(), scoped.split()
    return bool(
        target_words and scoped_words
        and (target == scoped or target_words[0] == scoped_words[0])
    )


def normalize_gates(raw_gates, rubric, evidence_corpus="", option_key=None, option_name=None, attributes=None):
    criteria = (rubric or {}).get("criteria") if isinstance((rubric or {}).get("criteria"), list) else []
    from .decision_state import rubric_is_scoring_authorized
    # Gates belong to any rubric the user authorized scoring against, including
    # Jaspen's proposed criteria after an explicit "score now". Dropping them
    # here while the judge validator still requires them fails every score.
    approved = rubric_is_scoring_authorized(rubric)
    option_key = str(option_key or "").strip()
    definitions = {
        str(item.get("key")): item
        for item in criteria
        if isinstance(item, dict)
        and item.get("gate")
        and item.get("key")
        and _gate_applies(item, option_key, option_name)
    }
    if not approved:
        return []
    supplied = {
        str(item.get("key")): item
        for item in (raw_gates or [])
        if isinstance(item, dict)
        and item.get("key")
        and _gate_applies(item, option_key, option_name)
    }
    normalized = []
    for key, definition in definitions.items():
        item = supplied.get(key) or {}
        structured = _structured_gate_result(definition, attributes)
        evidence = _grounded_gate_evidence(item, evidence_corpus)
        source = str(item.get("source") or ("user" if evidence else "assumed")).lower()
        if source in {"user", "document", "conversation"} and evidence and getattr(evidence_corpus, "documents", []):
            if not any(_quote_in_corpus(quote, str(evidence_corpus)) for quote in evidence):
                source = "document"
        confidence = str(item.get("confidence") or ("medium" if evidence else "assumed")).lower()
        judged_status = str(item.get("status") or "unknown").lower()
        # The model owns semantic judgment; code owns grounding. A PASS/FAIL
        # without a verified citation is demoted to UNKNOWN. No word list or
        # substring rule is allowed to manufacture semantic meaning.
        status = judged_status if judged_status in {"pass", "fail"} and evidence else "unknown"
        basis = item.get("basis") or item.get("rationale") or None
        if structured:
            status = structured["status"]
            evidence = structured["evidence"]
            confidence = structured["confidence"]
            source = structured["source"]
            basis = structured["basis"]
        elif source == "assumed":
            status = "unknown"
        if status == "unknown" and not evidence and not structured:
            basis = "No verified evidence yet"
            source = "assumed"
            confidence = "assumed"
        normalized.append({
            "key": key,
            "label": definition.get("label") or key,
            "rule": definition.get("gate_rule") or definition.get("description") or "",
            "status": status,
            "evidence": evidence,
            "basis": basis,
            "confidence": confidence,
            "source": source,
        })
    return normalized


def recommendation_inputs_fingerprint(scorecard, kit):
    payload = {
        "score": scorecard.get("jaspen_score"),
        "confidence": scorecard.get("data_confidence"),
        "dimensions": {key: {"score": value.get("score"), "confidence": value.get("confidence"), "what_would_improve": value.get("what_would_improve")} for key, value in (scorecard.get("dimensions") or {}).items() if isinstance(value, dict)},
        "gates": scorecard.get("gates") or [],
        "kit": kit["key"],
        "version": kit["version"],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def apply_decision_kit(scorecard, *, decision_kit=None, decision_kit_version=None, kit_context=None, evidence_corpus="", force_recommendation=False):
    output = dict(scorecard or {})
    if not decision_kit:
        return output
    kit = get_decision_kit(decision_kit, version=decision_kit_version or None)
    output["decision_kit"] = kit["key"]
    output["decision_kit_version"] = int(decision_kit_version or kit["version"])
    output["attributes"] = dict(output.get("attributes") or {})
    output["metrics"] = calculate_metrics(output["attributes"], kit.get("metrics"), context=kit_context)
    # Stored rubrics do not keep the kit's gate bindings (fact_key, resolver),
    # so attach them here as scoring does; otherwise re-reading a card turns
    # fact-resolved gates (pass/fail) back into "unknown".
    output["gates"] = normalize_gates(
        output.get("gates"),
        rubric_with_kit_gate_config(output.get("scoring_rubric") or output.get("rubric"), kit),
        evidence_corpus,
        option_key=output.get("option_key"),
        option_name=output.get("project_name") or output.get("initiative_name") or output.get("name"),
        attributes=output.get("attributes"),
    )
    inputs_hash = recommendation_inputs_fingerprint(output, kit)
    existing = output.get("recommendation") if isinstance(output.get("recommendation"), dict) else None
    existing_version = ((existing or {}).get("thresholds_used") or {}).get("version")
    same_inputs = (existing or {}).get("inputs_fingerprint") == inputs_hash
    # A newer kit never rewrites an open recommendation silently. Explicit
    # recompute or a new scoring pass supplies force_recommendation=True.
    if existing and existing_version and int(existing_version) != kit["version"] and not force_recommendation:
        return output
    if existing and same_inputs and not force_recommendation:
        return output
    deadline_key = (kit.get("plan_bindings") or {}).get("deadline")
    due_by = None
    if deadline_key and not str(deadline_key).startswith("context:"):
        entry = output["attributes"].get(deadline_key)
        due_by = entry.get("value") if isinstance(entry, dict) else entry
    elif str(deadline_key).startswith("context:"):
        entry = (kit_context or {}).get(str(deadline_key).split(":", 1)[1])
        due_by = entry.get("value") if isinstance(entry, dict) else entry
    recommendation = recommend(output, kit, due_by=due_by)
    recommendation["inputs_fingerprint"] = inputs_hash
    output["recommendation"] = recommendation
    return output
