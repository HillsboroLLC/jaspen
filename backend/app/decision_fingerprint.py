"""Compatibility wrapper around the shared canonical decision state."""

from .decision_state import canonical_decision_state, decision_state_fingerprint


def scoring_fingerprint(
    *, option_key, attributes, rubric, objective, decision_kit,
    decision_kit_version, evidence_corpus=None, facts_text=None,
    option_name=None, canonical_evidence=None, gates=None,
    methodology_key=None, methodology_version=None, model_tier=None, schema_version=None, user_text=None,
):
    """``schema_version`` compares with a card saved under an earlier schema (its own, for the same card)."""
    # The judge reads all of the user's words, so those words are part of the
    # match: anything new they wrote is scored, not answered with an old card.
    state = canonical_decision_state(
        option_key=option_key,
        option_name=option_name,
        attributes=attributes,
        rubric=rubric,
        objective=objective,
        gates=gates or ((rubric or {}).get("criteria") or []),
        decision_kit=decision_kit,
        decision_kit_version=decision_kit_version,
        canonical_evidence=canonical_evidence,
        **({"methodology_key": methodology_key} if methodology_key is not None else {}),
        **({"methodology_version": methodology_version} if methodology_version is not None else {}),
        model_tier=model_tier,
        evidence_corpus=evidence_corpus,
        user_text=user_text,
    )
    if schema_version is not None:
        state["schema_version"] = schema_version
    return decision_state_fingerprint(state)
