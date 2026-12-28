import json
import pytest
from datetime import date, datetime, timedelta, timezone


FIXED_TODAY = date(2026, 10, 11)


def _pin_today(monkeypatch):
    """Resolve deadline gates against a fixed date so these tests never expire."""
    from app import decision_processing

    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            moment = cls(FIXED_TODAY.year, FIXED_TODAY.month, FIXED_TODAY.day, 12, tzinfo=timezone.utc)
            return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

    monkeypatch.setattr(decision_processing, "datetime", _FixedDatetime)


def test_relative_deadline_uses_message_date_and_keeps_provenance(app, monkeypatch):
    _pin_today(monkeypatch)
    from app.decision_facts import attach_relative_reference, ground_user_evidence, normalize_fact_entry
    from app.decision_kits import get_decision_kit

    evidence = "submission is due in 5 weeks"
    session = {"chat_history": [{
        "role": "user", "content": f"Denver Water: {evidence}.",
        "timestamp": "2026-10-11T14:30:00Z",
    }]}
    raw = attach_relative_reference({
        "value": {"relative": {"amount": 5, "unit": "weeks"}},
        "source": "user", "evidence": evidence,
    }, session)
    key, fact = normalize_fact_entry("submission_due", raw, kit=get_decision_kit("rfp_bid"))

    assert key == "submission_due"
    assert fact["value"] == "2026-11-15"
    assert fact["reference_date"] == "2026-10-11"
    assert fact["relative"] == {"amount": 5, "unit": "weeks"}
    assert ground_user_evidence(
        key, fact["value"], evidence, session["chat_history"][0]["content"],
        kit=get_decision_kit("rfp_bid"), relative=fact["relative"],
    ) == evidence
    from app.decision_processing import _structured_gate_result
    gate = {"key": "submission_deadline", "fact_key": "submission_due", "resolver": "future_date"}
    assert _structured_gate_result(gate, {"submission_due": fact})["status"] == "pass"


def test_relative_deadline_grounding_rejects_wrong_amount_or_unit(app):
    from app.decision_facts import ground_user_evidence
    from app.decision_kits import get_decision_kit

    kit = get_decision_kit("rfp_bid")
    assert ground_user_evidence(
        "submission_due", "2026-11-15", "due in 5 weeks", "due in 5 weeks",
        kit=kit, relative={"amount": 4, "unit": "weeks"},
    ) is None
    assert ground_user_evidence(
        "submission_due", "2026-11-15", "due in 5 weeks", "due in 5 weeks",
        kit=kit, relative={"amount": 5, "unit": "months"},
    ) is None


def test_gate_dimensions_never_change_weighted_score(app):
    from app.routes.strategy import _recompute_jaspen_score

    without_gate = {"dimensions": {"fit": {"score": 72, "confidence": "high"}}}
    with_gate = {"dimensions": {
        "fit": {"score": 72, "confidence": "high"},
        "must_have": {"score": 0, "confidence": "high"},
    }}
    _recompute_jaspen_score(without_gate, {"fit": 1.0})
    _recompute_jaspen_score(with_gate, {"fit": 1.0})
    assert with_gate["jaspen_score"] == without_gate["jaspen_score"] == 72


def test_governed_extraction_candidates_normalize_types_units_and_provenance(app):
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit

    facts = normalize_option_facts({
        "margin": {"value": "4.5%", "source": "user", "evidence": "expected margin 4.5%"},
        "win_chance": {"value": "25%", "source": "user", "evidence": "win probability 25%"},
        "contract_amount": {"value": "$60M", "source": "user", "evidence": "contract value $60M"},
        "proposal_due_date": {"value": "November 14, 2026", "source": "user", "evidence": "submission deadline November 14, 2026"},
        "team": {"value": ["Lee", "Morgan"], "source": "user", "evidence": "Pursuit team includes Lee and Morgan"},
        "requirements": {"value": ["a bid bond", "signed form"], "source": "user", "evidence": "Mandatory requirements include a bid bond; signed form"},
    }, kit=get_decision_kit("rfp_bid"))

    assert facts["margin_pct"] == {"value": 4.5, "source": "user", "evidence": "expected margin 4.5%", "unit": "percent_points"}
    assert facts["win_probability"]["value"] == 25
    assert facts["contract_value"]["value"] == 60_000_000
    assert facts["contract_value"]["unit"] == "USD"
    assert facts["submission_due"]["value"] == "2026-11-14"
    assert facts["team"]["value"] == [{"name": "Lee"}, {"name": "Morgan"}]
    assert facts["mandatory_requirements"]["value"] == ["a bid bond", "signed form"]


def test_unknown_and_invalid_fields_are_rejected_without_losing_valid_facts(app):
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit

    kit = get_decision_kit("rfp_bid")
    rejected = []
    facts = normalize_option_facts({
        "proposal_due_date": {"value": "11/14/2026", "source": "user"},
        "fictional_total": {"value": 10},
        "margin_pct": {"value": 140},
        "contract_value": {"value": "$60M"},
    }, kit=kit, rejected_fields=rejected)

    assert facts["submission_due"]["value"] == "2026-11-14"
    assert facts["contract_value"]["value"] == 60_000_000
    assert "fictional_total" not in facts
    assert "margin_pct" not in facts
    assert {item["field"] for item in rejected} == {"fictional_total", "margin_pct"}


def test_explicit_submission_date_is_captured_when_provider_omits_it(app):
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit

    facts = normalize_option_facts(
        {},
        kit=get_decision_kit("rfp_bid"),
        source_text="Denver Water: submission due November 20, 2026.",
        extract=True,
        extract_types={"date"},
    )

    assert facts["submission_due"] == {
        "value": "2026-11-20",
        "source": "user",
        "evidence": "submission due November 20, 2026",
    }


def test_missing_gate_evidence_becomes_unknown_without_rejecting_scorecard(app, monkeypatch):
    from app.routes import strategy

    rubric = {"approval_status": "approved", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 1.0},
        {"key": "unverified_gate", "label": "Unverified requirement", "gate": True},
    ]}
    response = {
        "dimensions": {"fit": {
            "score": 70, "confidence": "medium", "source": "conversation",
            "evidence": ["The option fits our stated strategy."], "rationale": "Grounded.",
        }},
        "gates": [{
            "key": "unverified_gate", "status": "pass", "confidence": "medium",
            "source": "conversation", "evidence": [], "basis": "",
        }],
    }
    monkeypatch.setattr(
        strategy, "_strategy_generate_reply",
        lambda *a, **k: (json.dumps(response), {"provider": "test"}),
    )

    card = strategy._generate_jaspen_scorecard(
        None, "Option", "test", rubric=rubric,
        evidence_corpus="The option fits our stated strategy.",
    )

    assert card["gates"] == [{
        "key": "unverified_gate",
        "label": "Unverified requirement",
        "rule": "",
        "status": "unknown",
        "evidence": [],
        "basis": "No verified evidence yet",
        "confidence": "assumed",
        "source": "assumed",
    }]


def test_three_bid_rfp_dates_surety_metrics_and_verdicts(app, monkeypatch):
    _pin_today(monkeypatch)
    from app.routes import strategy
    from app.decision_kits import get_decision_kit

    kit = get_decision_kit("rfp_bid")
    rubric = {"approval_status": "approved", "criteria": [
        *[dict(item) for item in kit["starter_rubric"]],
        *[
            {
                "key": item["key"], "label": item["label"], "weight": 0,
                "gate": True, "gate_rule": item["rule"],
            }
            for item in kit["gate_suggestions"]
        ],
    ]}

    current_quote = {"value": ""}

    def provider(_messages, **_kwargs):
        quote = current_quote["value"]
        return json.dumps({
            "dimensions": {
                item["key"]: {
                    "score": 70, "confidence": "medium", "source": "conversation",
                    "evidence": [quote], "rationale": "Grounded in the supplied bid facts.",
                }
                for item in kit["starter_rubric"]
            },
            "gates": [],
        }), {"provider": "test"}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", provider)
    options = [
        ("Denver", 12_000_000, 35, 3.6, 45_000, "confirmed", 151_200, 3.36, "Bid"),
        ("Adams", 10_000_000, 30, 4, 30_000, "pending", 120_000, 4, "Bid with conditions"),
        ("CDOT", 20_000_000, 25, 3, 80_000, "declined", 150_000, 1.875, "No-Bid"),
    ]
    for name, contract, win, margin, pursuit, surety, expected_value, roi, verdict in options:
        quote = (
            f"{name}: Contract value ${contract}. Win probability {win}%. Margin {margin}%. "
            f"Pursuit cost ${pursuit}. Surety {surety}. Submission due November 20, 2026."
        )
        current_quote["value"] = quote
        attributes = {
            "contract_value": {"value": contract, "source": "user", "evidence": quote},
            "win_probability": {"value": win, "source": "user", "evidence": quote},
            "margin_pct": {"value": margin, "source": "user", "evidence": quote},
            "pursuit_cost": {"value": pursuit, "source": "user", "evidence": quote},
            "surety_status": {"value": surety, "source": "user", "evidence": quote},
            "submission_due": {"value": "2026-11-20", "source": "user", "evidence": quote},
        }
        card = strategy._generate_jaspen_scorecard(
            None, quote, "test", rubric=rubric, attributes=attributes,
            evidence_corpus=quote, option_key=name.lower(), option_name=name,
            decision_kit="rfp_bid", decision_kit_version=1,
        )
        assert card["metrics"]["expected_value"]["value"] == expected_value
        assert card["metrics"]["pursuit_roi"]["value"] == roi
        if surety == "pending":
            assert card["recommendation"]["label"].startswith("Depends on confirming ")
        elif surety == "declined":
            assert card["recommendation"]["label"] == "No-Bid"
        else:
            assert card["recommendation"]["label"] == verdict
        deadline = next(gate for gate in card["gates"] if gate["key"] == "submission_deadline")
        assert deadline["status"] == "pass"


def test_submission_deadline_gate_is_deterministic_for_future_past_and_missing(app):
    from app.decision_kits import get_decision_kit
    from app.decision_processing import normalize_gates

    kit = get_decision_kit("rfp_bid")
    definition = next(item for item in kit["gate_suggestions"] if item["key"] == "submission_deadline")
    rubric = {"approval_status": "approved", "criteria": [{
        **definition, "gate": True, "gate_rule": definition["rule"],
    }]}
    future = (date.today() + timedelta(days=2)).isoformat()
    past = (date.today() - timedelta(days=2)).isoformat()

    assert normalize_gates([], rubric, "", attributes={
        "submission_due": {"value": future, "source": "user", "evidence": future},
    })[0]["status"] == "pass"
    assert normalize_gates([], rubric, "", attributes={
        "submission_due": {"value": past, "source": "user", "evidence": past},
    })[0]["status"] == "fail"
    missing = normalize_gates([], rubric, "", attributes={})[0]
    assert missing["status"] == "unknown"
    assert missing["basis"] == "No verified evidence yet"


def test_five_year_tco_alias_maps_to_vendor_selection_tco(app):
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit

    facts = normalize_option_facts(
        {"5yr_tco": {"value": "$12.5M", "source": "document", "evidence": "5yr TCO $12.5M"}},
        kit=get_decision_kit("rfp_vendor_selection"),
    )

    assert facts["tco"]["value"] == 12_500_000
    assert facts["tco"]["unit"] == "USD"


def test_assumed_fact_deterministically_caps_affected_confidence(app):
    from app.decision_facts import apply_assumption_confidence_caps
    from app.decision_kits import get_decision_kit

    card = {"dimensions": {
        "financial_attractiveness": {"score": 80, "confidence": "high"},
        "strategic_fit_relationship": {"score": 80, "confidence": "high"},
    }}
    facts = {"margin_pct": {
        "value": 4.5,
        "source": "assumed",
        "evidence": "",
        "assumption": {"basis": "working estimate", "bounds": [3, 6]},
    }}
    result = apply_assumption_confidence_caps(card, facts, get_decision_kit("rfp_bid"))

    assert result["dimensions"]["financial_attractiveness"]["confidence"] == "assumed"
    assert result["dimensions"]["strategic_fit_relationship"]["confidence"] == "high"
    assert result["assumption_register"][0]["field"] == "margin_pct"


def test_missing_win_probability_scores_with_assumed_confidence(app, monkeypatch):
    from app.routes import strategy

    rubric = {
        "approval_status": "proposed",
        "scoring_authorized_by": "explicit_score_request",
        "criteria": [
            {
                "key": "win_probability_competitive_position",
                "label": "Win probability & competitive position",
                "weight": 0.5,
            },
            {
                "key": "financial_attractiveness",
                "label": "Financial attractiveness",
                "weight": 0.5,
            },
        ],
    }
    response = {
        "dimensions": {
            "win_probability_competitive_position": {
                "score": 45,
                "confidence": "assumed",
                "source": "assumed",
                "evidence": [],
                "rationale": "Win probability was not provided.",
                "what_would_improve": "Provide a win-probability estimate and basis.",
            },
            "financial_attractiveness": {
                "score": 60,
                "confidence": "high",
                "source": "conversation",
                "evidence": ["Contract value $2,400,000 and expected margin 18%."],
                "rationale": "The contract value and margin are explicit.",
            },
        },
        "gates": [],
        "assumptions": ["Win probability is unknown."],
    }
    monkeypatch.setattr(
        strategy,
        "_strategy_generate_reply",
        lambda *a, **k: (json.dumps(response), {"provider": "test"}),
    )

    card = strategy._generate_jaspen_scorecard(
        None,
        "Denver Water",
        "test",
        rubric=rubric,
        attributes={
            "contract_value": {
                "value": 2_400_000,
                "source": "user",
                "evidence": "Contract value $2,400,000 and expected margin 18%.",
            },
            "margin_pct": {
                "value": 18,
                "source": "user",
                "evidence": "Contract value $2,400,000 and expected margin 18%.",
            },
        },
        evidence_corpus="Contract value $2,400,000 and expected margin 18%.",
        decision_kit="rfp_bid",
        decision_kit_version=1,
        option_key="denver-water",
    )

    assert card["dimensions"]["win_probability_competitive_position"]["confidence"] == "assumed"
    assert card["jaspen_score"] == 52


def test_user_stated_context_reaches_judge_and_only_unknown_criteria_become_neutral(
    app, monkeypatch, caplog,
):
    from app.routes import strategy

    quote = "We have done three similar water main jobs in the last two years."
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "qualifications_past_performance", "label": "Qualifications & past performance", "weight": 0.4},
        {"key": "delivery_capability_capacity", "label": "Delivery capability & capacity", "weight": 0.3},
        {"key": "strategic_fit_relationship", "label": "Strategic fit & relationship", "weight": 0.3},
    ]}
    response = {"dimensions": {
        "qualifications_past_performance": {
            "score": 30, "confidence": "medium", "source": "conversation",
            "evidence": [], "rationale": "The source material contains no information about relevant past projects.",
        },
        "delivery_capability_capacity": {
            "score": 0, "confidence": "assumed", "source": "assumed", "evidence": [],
            "rationale": "No information.", "what_would_improve": "Provide team and capacity evidence.",
        },
        "strategic_fit_relationship": {
            "score": 0, "confidence": "assumed", "source": "assumed", "evidence": [],
            "rationale": "No information.", "what_would_improve": "Describe the client relationship.",
        },
    }, "gates": []}
    prompts = []

    def provider(messages, **_kwargs):
        prompts.append(messages[0]["content"])
        return json.dumps(response), {"provider": "test"}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", provider)
    with caplog.at_level("INFO"):
        card = strategy._generate_jaspen_scorecard(
            None, "Water main RFP", "test", rubric=rubric,
            attributes={"past_project_experience": {
                "value": "Three similar water main jobs in the last two years",
                "source": "user", "evidence": quote,
            }},
            context_notes=[{
                "label": "local_project_history", "value": "three similar jobs",
                "source": "user", "attribution": "user-stated", "evidence": quote,
                "affects": ["qualifications_past_performance"],
            }],
            decision_kit="rfp_bid", decision_kit_version=1,
        )

    assert quote in prompts[0]
    assert '"past_project_experience"' in prompts[0]
    assert '"source": "user-stated"' in prompts[0]
    assert card["dimensions"]["qualifications_past_performance"]["rationale"] == (
        f"Based on what you told me: {quote}"
    )
    assert card["dimensions"]["qualifications_past_performance"]["score"] == 30
    assert card["dimensions"]["delivery_capability_capacity"]["score"] == 45
    assert card["dimensions"]["strategic_fit_relationship"]["score"] == 45
    assert [item["key"] for item in card["neutral_criteria"]] == [
        "delivery_capability_capacity", "strategic_fit_relationship",
    ]
    assert any("scorecard_neutral_value_adjusted" in message for message in caplog.messages)


def test_supported_criterion_keeps_provider_rationale(app):
    from app.routes import strategy
    from app.decision_kits import get_decision_kit

    quote = "We have done three similar water main jobs in the last two years."
    payload = {"dimensions": {"qualifications_past_performance": {
        "score": 72,
        "rationale": "Three recent comparable projects demonstrate relevant delivery experience.",
        "evidence": [],
    }}}
    result = strategy._apply_neutral_unknown_criteria(
        payload,
        [{"key": "qualifications_past_performance", "label": "Past performance"}],
        {"qualifications_past_performance"},
        attributes={"past_project_experience": {
            "value": quote, "source": "user", "evidence": quote,
        }},
        kit=get_decision_kit("rfp_bid"),
    )

    assert result["dimensions"]["qualifications_past_performance"]["rationale"] == (
        "Three recent comparable projects demonstrate relevant delivery experience."
    )


def test_failed_gate_does_not_zero_unrelated_unknown_criterion(app, monkeypatch):
    from app.routes import strategy

    quote = "Surety declined."
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "surety_confirmation", "label": "Surety", "gate": True, "gate_rule": "Surety is confirmed"},
        {"key": "strategic_fit_relationship", "label": "Strategic fit & relationship", "weight": 1.0},
    ]}
    response = {
        "dimensions": {"strategic_fit_relationship": {
            "score": 0, "confidence": "assumed", "source": "assumed", "evidence": [],
            "rationale": "No information.", "what_would_improve": "Describe the relationship.",
        }},
        "gates": [{
            "key": "surety_confirmation", "status": "fail", "confidence": "medium",
            "source": "conversation", "evidence": [quote], "basis": "Surety was declined.",
        }],
    }
    monkeypatch.setattr(
        strategy, "_strategy_generate_reply",
        lambda *a, **k: (json.dumps(response), {"provider": "test"}),
    )

    card = strategy._generate_jaspen_scorecard(
        None, "Option A", "test", rubric=rubric,
        attributes={"surety_status": {"value": "declined", "source": "user", "evidence": quote}},
        decision_kit="rfp_bid", decision_kit_version=1,
    )

    assert card["gates"][0]["status"] == "fail"
    assert card["dimensions"]["strategic_fit_relationship"]["score"] == 45
    assert card["neutral_criteria"][0]["key"] == "strategic_fit_relationship"


def test_batch_uses_the_same_scorer_and_result_as_single(app, monkeypatch):
    from app.routes import strategy

    response = {
        "dimensions": {
            "fit": {"score": 72, "confidence": "medium", "source": "conversation", "evidence": ["The user described strong fit."], "rationale": "Strong fit."},
            "risk": {"score": 62, "confidence": "low", "source": "inferred", "evidence": [], "rationale": "Risk is unresolved.", "what_would_improve": "Provide risk evidence."},
        },
        "gates": [],
        "assumptions": ["Risk evidence is missing."],
    }
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (json.dumps(response), {"provider": "test", "input_tokens": 1, "output_tokens": 1}))
    rubric = {"approved_by_user_at": "2026-10-05T00:00:00Z", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 0.6},
        {"key": "risk", "label": "Risk", "weight": 0.4, "is_risk": True},
    ]}
    corpus = "The user described strong fit."
    attributes = {"fit_evidence": {"value": "documented", "source": "user", "evidence": corpus}}
    single = strategy._generate_jaspen_scorecard(None, "Option A", "test", rubric=rubric, evidence_corpus=corpus, attributes=attributes)
    batch, _summary = strategy._generate_batch_scorecards(None, [{"name": "Option A", "attributes": attributes}], rubric=rubric, evidence_corpus=corpus, llm_model="test")

    for key in ("jaspen_score", "score_category", "data_confidence"):
        assert batch[0][key] == single[key]
    for criterion in ("fit", "risk"):
        left = dict(batch[0]["dimensions"][criterion])
        right = dict(single["dimensions"][criterion])
        left_refs = left.pop("evidence_references", [])
        right_refs = right.pop("evidence_references", [])
        assert left == right
        assert [ref["excerpt"] for ref in left_refs] == [ref["excerpt"] for ref in right_refs]
    assert batch[0]["attributes"] == single["attributes"] == attributes


def test_batch_and_single_apply_identical_per_option_gates(app, monkeypatch):
    from app.routes import strategy

    response = {
        "dimensions": {"fit": {"score": 70, "confidence": "medium", "source": "conversation", "evidence": ["deadline is feasible"], "rationale": "Feasible."}},
        "gates": [{"key": "deadline", "status": "pass", "confidence": "medium", "source": "conversation", "evidence": ["deadline is feasible"], "basis": "The cited confirmation satisfies the approved gate."}],
    }
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (json.dumps(response), {"provider": "test"}))
    rubric = {"approved_by_user_at": "2026-10-05T00:00:00Z", "criteria": [
        {"key": "deadline", "label": "Deadline", "gate": True, "gate_rule": "Can submit", "option_key": "opt-a"},
        {"key": "fit", "label": "Fit", "weight": 1},
    ]}
    attributes = {"mandatory_requirements": {"value": ["deadline"], "source": "user", "evidence": "deadline is feasible"}}
    kwargs = dict(rubric=rubric, evidence_corpus="deadline is feasible", attributes=attributes, decision_kit="rfp_bid", decision_kit_version=1, option_key="opt-a")
    single = strategy._generate_jaspen_scorecard(None, "A", "test", **kwargs)
    batch, _ = strategy._generate_batch_scorecards(None, [{"name": "A", "option_key": "opt-a", "attributes": attributes}], rubric=rubric, evidence_corpus="deadline is feasible", llm_model="test", decision_kit="rfp_bid", decision_kit_version=1)
    assert batch[0]["gates"] == single["gates"]
    assert single["gates"][0]["status"] == "pass"


def test_real_judge_path_publishes_reasoned_thin_evidence_as_assumed(app, monkeypatch):
    from app.routes import strategy

    rubric = {"approval_status": "approved", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 0.5},
        {"key": "risk", "label": "Risk", "weight": 0.5, "is_risk": True},
    ]}
    response = {
        "dimensions": {
            key: {
                "score": 45, "confidence": "assumed", "source": "assumed",
                "evidence": [], "rationale": "Insufficient information.",
                "what_would_improve": "Provide evidence.",
            }
            for key in ("fit", "risk")
        },
        "gates": [],
        "assumptions": ["The missing inputs were assumed."],
    }
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (json.dumps(response), {"provider": "test"}))
    attributes = {"contract_value": {"value": 14_000_000, "source": "user", "evidence": "Contract value $14M"}}

    card = strategy._generate_jaspen_scorecard(
        None, "Boulder", "test", rubric=rubric,
        attributes=attributes, evidence_corpus="Contract value $14M",
        option_key="opt-boulder", option_name="Boulder",
    )
    assert card["jaspen_score"] == 45
    assert all(dim["evidence_status"] == "assumed" for dim in card["dimensions"].values())
    assert all(dim["confidence"] == "assumed" for dim in card["dimensions"].values())


def test_uniform_assumed_with_reasoning_is_not_mistaken_for_empty_output(app, monkeypatch):
    from app.routes import strategy

    quotes = ["Revenue is $1M.", "Build-out is $200,000."]
    response = {
        "dimensions": {
            "fit": {
                "score": 45, "confidence": "assumed", "source": "assumed",
                "evidence": quotes, "rationale": "Defaulted despite evidence.",
                "what_would_improve": "Provide more evidence.",
            },
            "risk": {
                "score": 45, "confidence": "assumed", "source": "assumed",
                "evidence": [quotes[0]], "rationale": "Defaulted despite evidence.",
                "what_would_improve": "Provide more evidence.",
            },
        },
        "gates": [],
        "assumptions": ["The provider ignored the supplied facts."],
    }
    monkeypatch.setattr(
        strategy, "_strategy_generate_reply",
        lambda *a, **k: (json.dumps(response), {"provider": "test"}),
    )
    attributes = {
        "revenue": {"value": 1_000_000, "source": "user", "evidence": quotes[0]},
        "build_out_cost": {"value": 200_000, "source": "user", "evidence": quotes[1]},
    }
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 0.5},
        {"key": "risk", "label": "Risk", "weight": 0.5, "is_risk": True},
    ]}

    card = strategy._generate_jaspen_scorecard(
        None, "Boulder", "test", rubric=rubric,
        attributes=attributes, evidence_corpus=" ".join(quotes),
        option_key="opt-boulder", option_name="Boulder",
    )
    assert card["jaspen_score"] == 45
    assert card["initial_jaspen_score"] == 45


def test_empty_default_judgment_retries_once_then_fails_cleanly(app, monkeypatch):
    from app.routes import strategy

    calls = []
    response = {"dimensions": {
        key: {"score": 45, "confidence": "assumed", "source": "assumed", "evidence": []}
        for key in ("fit", "risk")
    }, "gates": []}

    def provider(messages, **kwargs):
        calls.append(messages[0]["content"])
        return json.dumps(response), {"provider": "test", "model": "mock", "input_tokens": 2, "output_tokens": 3}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", provider)
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 0.5},
        {"key": "risk", "label": "Risk", "weight": 0.5},
    ]}
    with pytest.raises(strategy.UngroundedScorecardJudgment, match="without reasoning") as caught:
        strategy._generate_jaspen_scorecard(None, "A", "test", rubric=rubric)
    assert len(calls) == 2
    assert "RETRY REQUIRED" in calls[1]
    assert caught.value.jaspen_usage["degraded"] is True


def test_missing_confidence_retries_and_is_never_filled(app, monkeypatch):
    from app.routes import strategy

    calls = []
    response = {"dimensions": {
        "fit": {"score": 61, "source": "conversation", "evidence": ["Useful input"], "rationale": "Useful input supports fit."},
    }, "gates": []}
    monkeypatch.setattr(
        strategy, "_strategy_generate_reply",
        lambda messages, **kwargs: (calls.append(messages[0]["content"]) or json.dumps(response), {"provider": "test"}),
    )
    rubric = {"approval_status": "approved", "criteria": [{"key": "fit", "label": "Fit", "weight": 1.0}]}
    with pytest.raises(strategy.UngroundedScorecardJudgment, match="invalid confidence"):
        strategy._generate_jaspen_scorecard(None, "A", "test", rubric=rubric, evidence_corpus="Useful input")
    assert len(calls) == 2


def test_formatting_only_repairs_are_logged_without_retry(app, monkeypatch, caplog):
    from app.routes import strategy

    calls = []
    wrapped = "Result follows:\n" + json.dumps({"dimensions": {
        "fit": {"score": "61", "confidence": "MEDIUM", "source": "CONVERSATION", "evidence": ["Useful input"], "rationale": "Useful input supports fit."},
    }, "gates": []}) + "\nEnd."
    monkeypatch.setattr(
        strategy, "_strategy_generate_reply",
        lambda *args, **kwargs: (calls.append(1) or wrapped, {"provider": "test"}),
    )
    rubric = {"approval_status": "approved", "criteria": [{"key": "fit", "label": "Fit", "weight": 1.0}]}
    with caplog.at_level("INFO"):
        card = strategy._generate_jaspen_scorecard(None, "A", "test", rubric=rubric, evidence_corpus="Useful input")
    assert len(calls) == 1
    assert card["dimensions"]["fit"]["raw_score"] == 61
    assert "extracted_json_object" in card["formatting_repairs"]
    assert any("scorecard_formatting_repaired" in message for message in caplog.messages)


def test_gate_judge_path_requires_and_preserves_exact_canonical_citation(app, monkeypatch):
    from app.routes import strategy

    rubric = {"approval_status": "approved", "criteria": [
        {"key": "surety", "label": "Surety", "gate": True, "gate_rule": "Surety response"},
        {"key": "fit", "label": "Fit", "weight": 1.0},
    ]}
    cases = [
        ("surety confirmed in writing", "pass"),
        ("surety declined", "fail"),
        ("still waiting on confirmation", "unknown"),
    ]
    for quote, status in cases:
        response = {
            "dimensions": {"fit": {
                "score": 70, "confidence": "medium", "source": "conversation",
                "evidence": [quote], "rationale": "The cited fact supports this judgment.",
            }},
            "gates": [{
                "key": "surety", "status": status, "confidence": "medium",
                "source": "conversation", "evidence": [quote],
                "basis": "The cited canonical evidence establishes this status.",
            }],
        }
        monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, _response=response, **k: (json.dumps(_response), {"provider": "test"}))
        attributes = {"mandatory_requirements": {"value": ["surety"], "source": "user", "evidence": quote}}
        card = strategy._generate_jaspen_scorecard(
            None, "Boulder", "test", rubric=rubric,
            attributes=attributes, evidence_corpus=quote,
            option_key="opt-boulder", option_name="Boulder",
        )
        assert card["gates"][0]["status"] == status
        assert card["gates"][0]["evidence"] == [quote]


@pytest.mark.parametrize("fact_value,quote,status", [
    ("confirmed", "surety confirmed in writing", "pass"),
    ("declined", "surety declined", "fail"),
    ("pending", "still pending", "unknown"),
])
def test_rfp_surety_gate_receives_bound_canonical_evidence(app, monkeypatch, fact_value, quote, status):
    from app.routes import strategy

    rubric = {"approval_status": "approved", "criteria": [
        {"key": "surety_confirmation", "label": "Surety / bond confirmation", "gate": True, "gate_rule": "surety can support the required bond"},
        {"key": "delivery_capability_capacity", "label": "Delivery", "weight": 1.0},
    ]}
    response = {
        "dimensions": {"delivery_capability_capacity": {
            "score": 70, "confidence": "medium", "source": "conversation",
            "evidence": [quote], "rationale": "Grounded in the cited surety evidence.",
        }},
        "gates": [{
            "key": "surety_confirmation", "status": status, "confidence": "medium",
            "source": "conversation", "evidence": [quote], "basis": "The cited surety evidence establishes this status.",
        }],
    }
    prompts = []
    def provider(messages, **_kwargs):
        prompts.append(messages[0]["content"])
        return json.dumps(response), {"provider": "test"}
    monkeypatch.setattr(strategy, "_strategy_generate_reply", provider)
    attributes = {"surety_status": {"value": fact_value, "source": "user", "evidence": quote}}
    card = strategy._generate_jaspen_scorecard(
        None, "Boulder", "test", rubric=rubric, attributes=attributes,
        evidence_corpus=quote, decision_kit="rfp_bid", decision_kit_version=1,
        option_key="opt-boulder", option_name="Boulder",
    )
    assert '"gate_keys"' in prompts[0] and '"surety_confirmation"' in prompts[0]
    assert card["gates"][0]["status"] == status
    assert card["gates"][0]["evidence"] == [quote]


def test_rfp_gate_keeps_verified_evidence_when_typed_status_is_missing(app, monkeypatch):
    from app.routes import strategy

    quote = "surety confirmed in writing"
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "surety_confirmation", "label": "Surety / bond confirmation", "gate": True},
        {"key": "delivery_capability_capacity", "label": "Delivery", "weight": 1.0},
    ]}
    response = {
        "dimensions": {"delivery_capability_capacity": {
            "score": 70, "confidence": "medium", "source": "conversation",
            "evidence": [quote], "rationale": "Grounded.",
        }},
        "gates": [{
            "key": "surety_confirmation", "status": "pass", "confidence": "medium",
            "source": "conversation", "evidence": [quote], "basis": "The citation confirms surety support.",
        }],
    }
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (json.dumps(response), {"provider": "test"}))
    attributes = {"mandatory_requirements": {"value": ["surety"], "source": "user", "evidence": quote}}
    card = strategy._generate_jaspen_scorecard(
        None, "Boulder", "test", rubric=rubric, attributes=attributes,
        evidence_corpus=quote, decision_kit="rfp_bid", decision_kit_version=1,
        option_key="opt-boulder", option_name="Boulder",
    )
    assert card["gates"][0]["status"] == "pass"
    assert card["gates"][0]["evidence"] == [quote]


def test_gate_scoped_to_another_option_is_not_applied(app):
    from app.decision_processing import normalize_gates

    rubric = {"approved_by_user_at": "now", "criteria": [
        {"key": "bond", "label": "Bond", "gate": True, "option_key": "aurora"},
    ]}
    raw = [{"key": "bond", "status": "fail", "evidence": ["bond unavailable"], "source": "user"}]
    assert normalize_gates(raw, rubric, "bond unavailable", option_key="commerce") == []


def test_natural_language_option_only_gate_applies_to_one_option(app):
    from app.decision_processing import normalize_gates
    rubric = {"approved_by_user_at": "now", "criteria": [
        {"key": "bond", "label": "Bond", "gate": True, "scope": "Option C only"},
    ]}
    raw = [{"key": "bond", "status": "fail", "source": "user", "confidence": "high", "evidence": ["bond unavailable"]}]
    assert normalize_gates(raw, rubric, "bond unavailable", option_name="Option A") == []
    assert normalize_gates(raw, rubric, "bond unavailable", option_name="Option B") == []
    assert normalize_gates(raw, rubric, "bond unavailable", option_name="Option C")[0]["status"] == "fail"


def test_gate_judgments_are_grounded_but_never_inferred_from_words(app):
    from app.decision_processing import normalize_gates
    rubric = {"approved_by_user_at": "now", "criteria": [
        {"key": "sbe", "label": "SBE participation", "gate": True, "gate_rule": "Reach 25% SBE participation"},
        {"key": "epic", "label": "Epic integration", "gate": True, "gate_rule": "Vendor has integrated with Epic"},
        {"key": "insurance", "label": "Insurance", "gate": True, "gate_rule": "Insurance is confirmed"},
    ]}
    corpus = (
        "We cannot reach 25% SBE participation. RegionalERP has never integrated with Epic. "
        "Insurance documentation is still under review."
    )
    raw = [
        {"key": "sbe", "status": "fail", "source": "conversation", "confidence": "medium", "evidence": ["We cannot reach 25% SBE participation."]},
        {"key": "epic", "status": "fail", "source": "conversation", "confidence": "medium", "evidence": ["RegionalERP has never integrated with Epic."]},
        {"key": "insurance", "status": "pass", "source": "conversation", "confidence": "medium", "evidence": ["invented quote"]},
    ]
    result = {gate["key"]: gate for gate in normalize_gates(raw, rubric, corpus)}
    assert result["sbe"]["status"] == "fail"
    assert result["sbe"]["evidence"] == ["We cannot reach 25% SBE participation."]
    assert result["epic"]["status"] == "fail"
    assert result["insurance"]["status"] == "unknown"

    passed = normalize_gates([{
        "key": "epic", "status": "pass", "source": "conversation", "confidence": "medium",
        "evidence": ["Workday has successfully integrated with Epic."],
    }], rubric, "Workday has successfully integrated with Epic.")
    assert {gate["key"]: gate["status"] for gate in passed}["epic"] == "pass"
    # Code does not reinterpret even strongly worded prose without a judgment.
    assert {gate["key"]: gate["status"] for gate in normalize_gates([], rubric, corpus)} == {
        "sbe": "unknown", "epic": "unknown", "insurance": "unknown",
    }


def test_typed_gate_fact_resolves_in_code_and_free_text_gate_is_not_cacheable(app):
    from app.decision_processing import normalize_gates
    from app.decision_state import canonical_decision_state, state_is_reusable

    rubric = {"approval_status": "approved", "criteria": [
        {
            "key": "epic", "label": "Epic integration", "gate": True,
            "gate_rule": "Integration verified", "fact_key": "epic_verified",
            "pass_value": True,
        },
        {"key": "fit", "label": "Fit", "weight": 1.0},
    ]}
    attributes = {"epic_verified": {
        "value": False, "source": "document", "evidence": "Integration record: not verified",
    }}
    result = normalize_gates(
        [{"key": "epic", "status": "pass", "evidence": ["Integration record: not verified"]}],
        rubric,
        "Integration record: not verified",
        attributes=attributes,
    )
    assert result[0]["status"] == "fail"
    assert result[0]["basis"] == "Resolved from canonical fact epic_verified."
    typed_state = canonical_decision_state(
        option_key="vendor", attributes=attributes, rubric=rubric,
        gates=rubric["criteria"],
    )
    assert state_is_reusable(typed_state) is True

    prose_gate = {**rubric, "criteria": [
        {"key": "epic", "label": "Epic integration", "gate": True, "gate_rule": "Integration verified"},
        rubric["criteria"][1],
    ]}
    assert state_is_reusable(canonical_decision_state(
        option_key="vendor", attributes=attributes, rubric=prose_gate,
        gates=prose_gate["criteria"],
    )) is False


def test_rfp_kit_fact_bindings_make_complete_canonical_state_reusable(app):
    from app.decision_kits import get_decision_kit
    from app.decision_state import canonical_decision_state, state_is_reusable

    kit = get_decision_kit("rfp_bid")
    rubric = {"approval_status": "approved", "criteria": [
        *[dict(item) for item in kit["starter_rubric"]],
        *[{
            "key": gate["key"], "label": gate["label"], "gate": True,
            "gate_rule": gate["rule"], "weight": 0,
        } for gate in kit["gate_suggestions"]],
    ]}
    state = canonical_decision_state(
        option_key="adams", option_name="Adams County",
        attributes={
            "submission_due": {"value": "2026-11-25", "source": "user"},
            "surety_status": {"value": "pending", "source": "user"},
        },
        rubric=rubric, gates=rubric["criteria"],
        decision_kit="rfp_bid", decision_kit_version=1,
    )

    assert state_is_reusable(state) is True


def test_model_overall_math_is_ignored_and_missing_values_stay_null(app, monkeypatch):
    from app.routes import strategy

    response = {"jaspen_score": 99, "component_scores": {}, "dimensions": {
        "fit": {"score": 50, "confidence": "medium", "source": "conversation", "evidence": ["Revenue is $5M"], "rationale": "Supported."},
        "value": {"score": 70, "confidence": "medium", "source": "conversation", "evidence": ["Revenue is $5M"], "rationale": "Supported."},
    }}
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (json.dumps(response), {"provider": "test"}))
    rubric = {"criteria": [{"key": "fit", "weight": 0.5}, {"key": "value", "weight": 0.5}]}
    card = strategy._generate_jaspen_scorecard(None, "A", "test", rubric=rubric, evidence_corpus="Revenue is $5M")
    assert card["jaspen_score"] == 60
    assert all(value is None for value in card["component_scores"].values())


def test_unsupported_numeric_chat_claim_is_removed(app):
    from app.routes.ai_agent import _sanitize_assistant_numeric_claims

    reply = _sanitize_assistant_numeric_claims(
        "The verified score is 72. ROI should be 18.5%.",
        user_message="",
        session={"result": {"id": "a", "jaspen_score": 72}},
    )
    assert "72" in reply
    assert "18.5%" not in reply

    wrong_context = _sanitize_assistant_numeric_claims(
        "The win probability is 25%. ROI is 25%.",
        user_message="The win probability is 25%.",
        session={},
    )
    assert "win probability is 25%" in wrong_context
    assert "ROI is 25%" not in wrong_context

    derived = _sanitize_assistant_numeric_claims(
        "$42M leaves $48M of your $90M headroom.",
        user_message="Contract value is $42M and maximum headroom is $90M.",
        session={},
    )
    assert "$48M" not in derived and "leaves" not in derived

    quoted = _sanitize_assistant_numeric_claims(
        "The user stated the contract value is $42M.",
        user_message="The user stated the contract value is $42M.",
        session={},
    )
    assert "$42M" in quoted


def test_score_it_now_bypasses_first_turn_confirmation_when_rubric_is_ready(app):
    from app.routes import ai_agent as agent
    ready = {"scoring_rubric": {
        "criteria": [{"key": "fit", "weight": 1}],
        "approval_status": "proposed", "presented_at": "2026-10-06T00:00:00Z",
    }}
    assert agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=1, mutations_this_turn=0,
        user_message="Score it now", user_request_quote="Score it now", session=ready,
    ) is None
    # That request approved the shown rubric, so Jaspen may score proactively from here: no fixed turn count.
    assert ready["scoring_rubric"]["approval_status"] == "approved"
    assert agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=1, mutations_this_turn=0,
        user_message="Tell me about it", session=ready,
    ) is None
    # With no rubric yet, a first turn still does not score unasked.
    blocked = agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=1, mutations_this_turn=0,
        user_message="Tell me about it", session={},
    )
    assert blocked["code"] == "confirmation_required"


@pytest.mark.parametrize('latest_message,user_request_quote', [
    ('Score the options', 'Score the options'),
    ('Can you score Bid A and Bid B?', 'score Bid A and Bid B'),
    ('That works, score both options', 'score both options'),
    ('Run the numbers', 'Run the numbers'),
    ('Go ahead', 'Go ahead'),
])
def test_verified_user_quote_allows_any_scoring_wording_on_first_turn(
    app, latest_message, user_request_quote,
):
    from app.routes import ai_agent as agent

    session = {'scoring_rubric': {
        'criteria': [{'key': 'fit', 'weight': 1}],
        'approval_status': 'proposed',
        'presented_at': '2026-10-19T12:00:00Z',
    }}

    assert agent.verify_user_quote(user_request_quote, latest_message) is True
    assert agent._guard_mutation_tool(
        'generate_scorecard', user_turn_count=1, mutations_this_turn=0,
        user_message=latest_message, user_request_quote=user_request_quote,
        session=session,
    ) is None
    assert session['scoring_intent'] == {'status': 'requested', 'source': 'user'}


def test_verify_user_quote_trims_ignores_case_and_requires_two_characters(app):
    from app.routes import ai_agent as agent

    assert agent.verify_user_quote('  SCORE THE OPTIONS  ', 'Please score the options now.') is True
    assert agent.verify_user_quote('x', 'x') is False
    assert agent.verify_user_quote('score these', 'Tell me about these options') is False


@pytest.mark.parametrize('user_request_quote', [None, 'Score the options'])
def test_missing_or_unverified_user_quote_keeps_scoring_on_proposal_path(
    app, user_request_quote,
):
    from app.routes import ai_agent as agent

    session = {'scoring_rubric': {
        'criteria': [{'key': 'fit', 'label': 'Fit', 'weight': 1}],
        'approval_status': 'proposed',
        'source': 'jaspen_proposed',
    }}
    result = agent._guard_mutation_tool(
        'generate_scorecard', user_turn_count=2, mutations_this_turn=0,
        user_message='Tell me about the options', user_request_quote=user_request_quote,
        session=session,
    )

    assert result['code'] == 'rubric_approval_required'
    assert result['confirmation_required'] is True
    assert result['actions'][0]['label'] == 'Approve rubric'
    assert 'scoring_intent' not in session


def test_scoring_tool_schemas_offer_optional_user_request_quote(app):
    from app.routes import ai_agent as agent

    tools = {
        item['name']: item
        for item in agent._anthropic_tool_definitions(enable_mutation_tools=True)
    }
    for tool_name in ('generate_scorecard', 'queue_scorecards'):
        schema = tools[tool_name]['input_schema']
        assert schema['properties']['user_request_quote']['type'] == 'string'
        assert 'user_request_quote' not in schema['required']
    rubric_schema = tools['set_scoring_rubric']['input_schema']
    assert rubric_schema['properties']['criteria_source']['enum'] == ['user', 'jaspen']
    assert rubric_schema['properties']['user_request_quote']['type'] == 'string'
    assert 'criteria_source' in rubric_schema['required']
    approval_schema = tools['approve_presented_rubric']['input_schema']
    assert approval_schema['required'] == ['user_request_quote', 'version']
    show_schema = tools['show_scoring_rubric']['input_schema']
    assert show_schema['properties'] == {'continue_after': {
        'type': 'boolean',
        'description': 'True only when this reply has more to do after the card. Omit it otherwise.',
    }}
    assert show_schema.get('required', []) == []
    assert show_schema['additionalProperties'] is False


def test_show_scoring_rubric_prepares_exact_card_without_recording_delivery(app, db, test_user):
    from app.routes import ai_agent as agent
    from app.routes.sessions import load_user_sessions, save_user_sessions

    thread_id = 'show-exact-rubric'
    stored = {
        'criteria': [
            {'key': 'price', 'label': 'Price', 'weight': 0.65},
            {'key': 'speed', 'label': 'Speed', 'weight': 0.35},
        ],
        'source': 'jaspen_proposed',
        'approval_status': 'proposed',
        'created_at': '2026-10-19T11:59:00Z',
    }
    assert save_user_sessions(test_user.id, {thread_id: {
        'session_id': thread_id,
        'scoring_rubric': stored,
    }})

    result = agent._execute_mutation_tool(
        'show_scoring_rubric', {},
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message='What yardsticks are we using?',
    )

    assert result['ok'] is True
    rows = {row['label']: row['weight_pct'] for row in result['artifact']['data']['criteria']}
    assert result['artifact']['type'] == 'rubric'
    assert rows == {'Price': 65, 'Speed': 35}
    assert result['rubric']['criteria'] == stored['criteria']
    durable = load_user_sessions(test_user.id)[thread_id]['scoring_rubric']
    assert durable['criteria'] == stored['criteria']
    assert durable['created_at'] == stored['created_at']
    assert 'presented_at' not in durable


def test_approve_presented_rubric_requires_verified_quote_and_exact_stored_rubric(app, db, test_user):
    from app.routes import ai_agent as agent
    from app.routes.sessions import load_user_sessions, save_user_sessions

    thread_id = 'explicit-rubric-approval'
    stored = {
        'criteria': [
            {'key': 'price', 'label': 'Price', 'weight': 0.5},
            {'key': 'speed', 'label': 'Speed', 'weight': 0.5},
        ],
        'source': 'jaspen_proposed',
        'approval_status': 'proposed',
        'presented_at': '2026-10-19T12:00:00Z',
        'created_at': '2026-10-19T11:59:00Z',
    }
    assert save_user_sessions(test_user.id, {thread_id: {
        'session_id': thread_id,
        'scoring_rubric': stored,
    }})

    rejected = agent._execute_mutation_tool(
        'approve_presented_rubric', {'user_request_quote': 'looks good'},
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message='works for me',
    )
    assert rejected['ok'] is False
    assert rejected['code'] == 'rubric_approval_quote_required'
    assert load_user_sessions(test_user.id)[thread_id]['scoring_rubric'] == stored

    approved = agent._execute_mutation_tool(
        'approve_presented_rubric', {'user_request_quote': 'works for me', 'version': agent.rubric_version(stored)},
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message='works for me',
    )
    assert approved['ok'] is True
    assert approved['rubric']['criteria'] == stored['criteria']
    assert approved['rubric']['created_at'] == stored['created_at']
    assert approved['rubric']['approval_status'] == 'approved'
    assert approved['rubric']['source'] == 'user'
    assert approved['rubric']['approved_by_user_at']


def test_approve_presented_rubric_without_presented_rubric_is_non_blocking_error(app, test_user):
    from app.routes import ai_agent as agent
    from app.routes.sessions import load_user_sessions, save_user_sessions

    thread_id = 'unshown-rubric-approval'
    assert save_user_sessions(test_user.id, {thread_id: {
        'session_id': thread_id,
        'scoring_rubric': {
            'criteria': [{'key': 'price', 'label': 'Price', 'weight': 1.0}],
            'source': 'jaspen_proposed',
            'approval_status': 'proposed',
        },
    }})
    result = agent._execute_mutation_tool(
        'approve_presented_rubric', {
            'user_request_quote': 'yes',
            'version': agent.rubric_version(load_user_sessions(test_user.id)[thread_id]['scoring_rubric']),
        },
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message='yes',
    )
    assert result['ok'] is False
    assert result['code'] == 'presented_rubric_required'
    assert result.get('confirmation_required') is not True


def test_user_owned_rubric_requires_source_and_verified_quote(app, test_user):
    from app.routes import ai_agent as agent

    message = 'price 50, speed 50'
    criteria = [{'label': 'Price', 'weight': 50}, {'label': 'Speed', 'weight': 50}]
    approved = agent._execute_mutation_tool(
        'set_scoring_rubric', {
            'criteria': criteria,
            'criteria_source': 'user',
            'user_request_quote': message,
        },
        user=test_user, user_id=test_user.id, thread_id='quoted-user-rubric',
        user_message=message,
    )
    assert approved['rubric']['approval_status'] == 'approved'
    assert approved['rubric']['source'] == 'user'
    assert [item['weight'] for item in approved['rubric']['criteria']] == [0.5, 0.5]

    proposed = agent._execute_mutation_tool(
        'set_scoring_rubric', {
            'criteria': criteria,
            'criteria_source': 'user',
            'user_request_quote': 'cost 50, speed 50',
        },
        user=test_user, user_id=test_user.id, thread_id='unquoted-user-rubric',
        user_message=message,
    )
    assert proposed['rubric']['approval_status'] == 'proposed'
    assert proposed['rubric']['source'] == 'jaspen_proposed'


def test_user_owned_rubric_replaces_kit_starter_proposal(app, test_user):
    from app.routes import ai_agent as agent
    from app.routes.sessions import load_user_sessions, save_user_sessions

    thread_id = 'replace-kit-starter'
    session = {
        'session_id': thread_id,
        'decision_kit': 'rfp_bid',
        'decision_kit_version': 1,
    }
    assert agent._ensure_decision_kit_starter_rubric(
        session, user_message='price 50, speed 50',
    ) is True
    assert session['scoring_rubric']['approval_status'] == 'proposed'
    assert save_user_sessions(test_user.id, {thread_id: session})

    result = agent._execute_mutation_tool(
        'set_scoring_rubric', {
            'criteria': [
                {'label': 'Price', 'weight': 50},
                {'label': 'Speed', 'weight': 50},
            ],
            'criteria_source': 'user',
            'user_request_quote': 'price 50, speed 50',
        },
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message='price 50, speed 50',
    )
    assert result['rubric']['approval_status'] == 'approved'
    durable = load_user_sessions(test_user.id)[thread_id]['scoring_rubric']
    assert durable['source'] == 'user'
    assert [item['label'] for item in durable['criteria'] if not item.get('gate')] == ['Price', 'Speed']


def test_proposed_rubric_is_not_self_approved_and_same_turn_score_approves(app, test_user, monkeypatch):
    from app.routes import ai_agent as agent
    criteria = [{"label": "Fit", "weight": 60}, {"label": "Risk", "weight": 40}]
    proposed = agent._execute_mutation_tool(
        "set_scoring_rubric", {"criteria": criteria}, user=test_user,
        user_id=test_user.id, thread_id="rubric-proposed", user_message="Here is a possible approach.",
    )
    assert proposed["rubric"]["approval_status"] == "proposed"
    assert "approved_by_user_at" not in proposed["rubric"]
    assert proposed["rubric"]["source"] == "jaspen_proposed"

    unseen = agent._execute_mutation_tool(
        "set_scoring_rubric", {"criteria": criteria}, user=test_user,
        user_id=test_user.id, thread_id="rubric-approved", user_message="Score it now",
    )
    assert unseen["rubric"]["approval_status"] == "proposed"
    assert "approved_by_user_at" not in unseen["rubric"]

    shown_session = {}
    agent._apply_rubric_action_to_session(shown_session, [{"result": unseen}])
    assert shown_session["scoring_rubric"]["presented_at"]
    assert agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=2, mutations_this_turn=0,
        user_message="Score it now", user_request_quote="Score it now", session=shown_session,
    ) is None
    approved = shown_session["scoring_rubric"]
    assert approved["approval_status"] == "approved"

    session = {}
    monkeypatch.setattr(agent, "_execute_mutation_tool", lambda *a, **k: {
        "ok": True, "tool": "set_scoring_rubric",
        "rubric": approved,
    })
    result, _ = agent._execute_local_tool(
        "set_scoring_rubric", {"criteria": criteria}, readiness={}, user=test_user,
        user_id=test_user.id, thread_id="rubric-proposed", user_turn_count=1,
        mutations_this_turn=0, user_message="Score it now", session=session,
    )
    assert result["ok"] and session["scoring_rubric"]["approved_by_user_at"]
    assert agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=1, mutations_this_turn=0,
        user_message="Score it now", user_request_quote="Score it now", session=session,
    ) is None


def test_gate_narration_uses_only_canonical_result(app):
    from app.routes.ai_agent import _sanitize_assistant_numeric_claims
    actions = [{"result": {"scorecard": {"gates": [
        {"key": "epic", "label": "Epic integration", "status": "fail"},
    ]}}}]
    corrected = _sanitize_assistant_numeric_claims(
        "The Epic integration gate passes. Continue evaluation.", actions=actions,
    )
    assert "Epic integration: FAIL." in corrected
    assert "gate passes" not in corrected
    premature = _sanitize_assistant_numeric_claims(
        "The SBE gate fails. Continue evaluation.", actions=[],
    )
    assert "SBE gate fails" not in premature
    assert "Continue evaluation" in premature


def test_single_and_batch_use_identical_judge_contract_and_outputs(app, monkeypatch):
    from app.routes import strategy
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit
    kit = get_decision_kit("rfp_bid")
    rubric = {"approved_by_user_at": "now", "criteria": list(kit["starter_rubric"])}
    corpus = "Workday: Contract value $14M. Margin 8%. Surety confirmed."
    attributes = normalize_option_facts({
        "contract_value": {"value": 14_000_000, "source": "user", "evidence": "Contract value $14M"},
        "margin_pct": {"value": 8, "source": "user", "evidence": "Margin 8%"},
        "surety_status": {"value": "confirmed", "source": "user", "evidence": "Surety confirmed."},
    }, kit=kit, extract=False)
    response = {"dimensions": {
        item["key"]: {"score": 63, "confidence": "medium", "source": "conversation", "evidence": ["Contract value $14M"], "rationale": "Grounded."}
        for item in kit["starter_rubric"]
    }, "gates": []}
    prompts = []
    def judge(messages, **kwargs):
        prompts.append(messages[0]["content"])
        return json.dumps(response), {"provider": "test"}
    monkeypatch.setattr(strategy, "_strategy_generate_reply", judge)
    common = dict(
        rubric=rubric, strategy_objective="balanced", evidence_corpus=corpus,
        decision_kit="rfp_bid", decision_kit_version=1, kit_context={},
    )
    single = strategy._generate_jaspen_scorecard(
        None, "Agent-authored single summary", "test", attributes=attributes,
        option_key="workday", option_name="Workday", **common,
    )
    batch, _ = strategy._generate_batch_scorecards(
        None, [{"name": "Workday", "description": "Different queued summary", "option_key": "workday", "attributes": attributes}],
        llm_model="test", **common,
    )
    assert prompts[0] == prompts[1]
    def stable(value):
        if isinstance(value, dict):
            return {key: stable(item) for key, item in value.items() if key not in {"id", "captured_at", "computed_at"}}
        if isinstance(value, list):
            return [stable(item) for item in value]
        return value
    for key in ("dimensions", "gates", "jaspen_score", "data_confidence", "recommendation"):
        assert stable(single[key]) == stable(batch[0][key])


def test_paraphrases_and_approval_timestamps_have_one_decision_identity(app):
    from app.decision_fingerprint import scoring_fingerprint
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit
    from app.decision_state import canonical_decision_state

    kit = get_decision_kit("rfp_bid")
    a = normalize_option_facts({
        "bonding_requirement": {
            "value": None, "source": "user",
            "evidence": "Surety has not yet confirmed whether it will bond this project.",
        },
    }, kit=kit)
    b = normalize_option_facts({
        "capacity_draw": {
            "value": None, "source": "user",
            "evidence": "We are waiting for the surety to tell us whether this job is bondable.",
        },
    }, kit=kit)
    rubric_a = {"approval_status": "approved", "approved_by_user_at": "first", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 1.0},
    ]}
    rubric_b = {**rubric_a, "approved_by_user_at": "later"}
    state_a = canonical_decision_state(
        option_key="hospital", attributes=a, rubric=rubric_a, objective="balanced",
        decision_kit="rfp_bid", decision_kit_version=1,
    )
    state_b = canonical_decision_state(
        option_key="hospital", attributes=b, rubric=rubric_b, objective="balanced",
        decision_kit="rfp_bid", decision_kit_version=1,
    )
    assert state_a == state_b
    base = dict(
        option_key="hospital", attributes=a, rubric=rubric_a, objective="balanced",
        decision_kit="rfp_bid", decision_kit_version=1,
    )
    assert scoring_fingerprint(**base, evidence_corpus="Bond approval is pending.") == scoring_fingerprint(
        **{**base, "attributes": b, "rubric": rubric_b},
        evidence_corpus="Waiting for surety confirmation.",
    )
    changed = normalize_option_facts({
        "capacity_draw": {"value": "$5M", "source": "user", "evidence": "Bond is $5M"},
    }, kit=kit)
    assert scoring_fingerprint(**base, evidence_corpus="a") != scoring_fingerprint(
        **{**base, "attributes": changed}, evidence_corpus="b",
    )


def test_same_fingerprint_batch_reuses_judgment_without_model_call(app, monkeypatch):
    from app.routes import strategy

    calls = []
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: calls.append(1))
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 1.0},
    ]}
    cached = {
        "jaspen_score": 64,
        "score_category": "Promising",
        "dimensions": {"fit": {"score": 64, "confidence": "medium"}},
        "gates": [],
    }
    cards, _summary, usage = strategy._generate_batch_scorecards(
        None,
        [{"name": "Workday", "option_key": "workday", "attributes": {
            "cost": {"value": 10, "source": "user", "evidence": "Cost is 10"},
        }}],
        rubric=rubric,
        llm_model="test",
        return_usage=True,
        reuse_lookup=lambda fingerprint, state: cached,
    )
    assert calls == []
    assert cards[0]["jaspen_score"] == 64
    assert cards[0]["reused_stored_result"] is True
    assert usage["total_tokens"] == 0


def test_explicit_assumption_affects_only_declared_criteria(app):
    from app.decision_facts import apply_assumption_confidence_caps, normalize_option_facts

    facts = normalize_option_facts({
        "market_size": {
            "value": 10, "source": "assumed", "evidence": "",
            "basis": "working estimate", "bounds": [5, 15], "affects": ["growth"],
        },
    })
    result = apply_assumption_confidence_caps({"dimensions": {
        "growth": {"score": 80, "confidence": "high"},
        "risk": {"score": 70, "confidence": "high"},
    }}, facts)
    assert result["dimensions"]["growth"]["confidence"] == "assumed"
    assert result["dimensions"]["risk"]["confidence"] == "high"
    assert result["assumption_register"][0]["basis"] == "working estimate"


def test_score_intent_is_structured_and_unseen_rubric_is_not_approved(app):
    from app.routes import ai_agent as agent

    session = {"scoring_rubric": {
        "approval_status": "proposed",
        "criteria": [{"key": "fit", "weight": 1.0}],
    }}
    error = agent._guard_mutation_tool(
        "generate_scorecard", user_turn_count=2, mutations_this_turn=0,
        user_message="Score it now", user_request_quote="Score it now", session=session,
    )
    assert error["code"] == "rubric_approval_required"
    assert session["scoring_intent"] == {"status": "requested", "source": "user"}
    assert session["scoring_rubric"]["approval_status"] == "proposed"


def test_general_and_rfp_use_the_same_state_schema_with_kit_as_overlay(app):
    from app.decision_state import canonical_decision_state

    common = dict(
        option_key="workday",
        attributes={"cost": {"value": 10, "source": "user", "evidence": "Cost is 10"}},
        rubric={"approval_status": "approved", "criteria": [{"key": "fit", "weight": 1}]},
        objective="cost",
    )
    general = canonical_decision_state(**common)
    rfp = canonical_decision_state(**common, decision_kit="rfp_vendor_selection", decision_kit_version=1)
    assert general.keys() == rfp.keys()
    assert {key: value for key, value in general.items() if key != "decision_kit"} == {
        key: value for key, value in rfp.items() if key != "decision_kit"
    }
    assert general["decision_kit"]["key"] is None
    assert rfp["decision_kit"] == {"key": "rfp_vendor_selection", "version": 1}


def test_canonical_judgment_is_reusable_across_sessions_and_org_members(db, test_user):
    from werkzeug.security import generate_password_hash
    from app.models import Organization, OrganizationMember, User, UserSession
    from app.scorecards import find_scorecard_by_fingerprint, upsert_scorecard

    org = Organization(name="Decision Org", owner_user_id=test_user.id)
    colleague = User(
        email="colleague@example.com", name="Colleague",
        password_hash=generate_password_hash("ValidPass1", method="pbkdf2:sha256"),
        subscription_plan="free", credits_remaining=300, seat_limit=1, max_seats=1,
    )
    db.session.add_all([org, colleague])
    db.session.flush()
    db.session.add_all([
        OrganizationMember(organization_id=org.id, user_id=test_user.id, role='owner', status='active'),
        OrganizationMember(organization_id=org.id, user_id=colleague.id, role='collaborator', status='active'),
        UserSession(
            user_id=test_user.id, session_id='source-session', name='Source',
            organization_id=org.id, created_by_user_id=test_user.id,
            visibility='team', shared_with_user_ids=[], payload={},
        ),
    ])
    test_user.active_organization_id = org.id
    colleague.active_organization_id = org.id
    upsert_scorecard(
        user_id=test_user.id,
        thread_id="source-session",
        organization_id=org.id,
        payload={
            "id": "canonical-source",
            "project_name": "Workday",
            "jaspen_score": 64,
            "decision_fingerprint": "same-state",
            "decision_state_reusable": True,
        },
    )
    db.session.commit()

    found = find_scorecard_by_fingerprint(
        colleague.id, "same-state", organization_id=org.id,
    )
    assert found is not None and found.thread_id == "source-session"
    assert find_scorecard_by_fingerprint(colleague.id, "same-state") is None

    # Access is checked on every retrieval, not cached when the card is made.
    source_session = UserSession.query.filter_by(session_id='source-session').one()
    source_session.visibility = 'private'
    db.session.commit()
    assert find_scorecard_by_fingerprint(
        colleague.id, 'same-state', organization_id=org.id,
    ) is None
    assert find_scorecard_by_fingerprint(
        test_user.id, 'same-state', organization_id=org.id,
    ) is not None


def test_private_teammate_scorecard_is_never_reused(db, test_user):
    from werkzeug.security import generate_password_hash
    from app.models import Organization, OrganizationMember, User, UserSession
    from app.scorecards import find_scorecard_by_fingerprint, upsert_scorecard

    org = Organization(name='Private Decision Org', owner_user_id=test_user.id)
    teammate = User(
        email='private-teammate@example.com', name='Private teammate',
        password_hash=generate_password_hash('ValidPass1', method='pbkdf2:sha256'),
        subscription_plan='free', credits_remaining=300, seat_limit=1, max_seats=1,
    )
    db.session.add_all([org, teammate])
    db.session.flush()
    db.session.add_all([
        OrganizationMember(organization_id=org.id, user_id=test_user.id, role='owner', status='active'),
        OrganizationMember(organization_id=org.id, user_id=teammate.id, role='collaborator', status='active'),
        UserSession(
            user_id=test_user.id, session_id='private-source', name='Private',
            organization_id=org.id, created_by_user_id=test_user.id,
            visibility='private', payload={},
        ),
    ])
    teammate.active_organization_id = org.id
    upsert_scorecard(
        user_id=test_user.id, thread_id='private-source', organization_id=org.id,
        payload={
            'id': 'private-source-card', 'project_name': 'Private option',
            'jaspen_score': 64, 'decision_fingerprint': 'private-state',
            'decision_state_reusable': True,
        },
    )
    db.session.commit()
    assert find_scorecard_by_fingerprint(
        teammate.id, 'private-state', organization_id=org.id,
    ) is None


def test_reused_scorecard_provenance_keeps_original_author(db, test_user):
    from app.models import UserSession
    from app.scorecards import reuse_provenance, upsert_scorecard

    db.session.add(UserSession(
        user_id=test_user.id, session_id='original-thread', name='Original',
        created_by_user_id=test_user.id, visibility='private', payload={},
    ))
    original = upsert_scorecard(
        user_id=test_user.id, thread_id='original-thread',
        payload={
            'id': 'original-card', 'project_name': 'Original option',
            'jaspen_score': 70, 'decision_fingerprint': 'original-state',
            'decision_state_reusable': True,
        },
    )
    db.session.flush()
    original_data = dict(original.data)
    first_link = reuse_provenance(original)
    reused = upsert_scorecard(
        user_id=test_user.id, thread_id='second-thread',
        payload={
            **original.data, 'id': 'reused-card', 'analysis_id': 'reused-card',
            'reuse_provenance': first_link,
        },
    )
    db.session.flush()
    second_link = reuse_provenance(reused)
    assert second_link['root_scorecard_id'] == original.id
    assert second_link['source_user_id'] == test_user.id
    assert original.data == original_data


def test_fingerprint_changes_for_methodology_kit_or_model_tier():
    from app.decision_fingerprint import scoring_fingerprint

    common = dict(
        option_key='option', attributes={'cost': {'value': 10, 'source': 'user'}},
        rubric={'approval_status': 'approved', 'criteria': [{'key': 'cost', 'weight': 1.0}]},
        objective='balanced', decision_kit='rfp_bid', decision_kit_version=1,
        model_tier='orbit', methodology_version='2',
    )
    baseline = scoring_fingerprint(**common)
    assert baseline != scoring_fingerprint(**{**common, 'decision_kit_version': 2})
    assert baseline != scoring_fingerprint(**{**common, 'methodology_version': '3'})
    assert baseline != scoring_fingerprint(**{**common, 'model_tier': 'titan'})


def test_schema_owned_aliases_cannot_create_duplicate_semantic_fields():
    from app.decision_facts import normalize_option_facts
    from app.decision_kits import get_decision_kit
    from app.decision_state import store_option_attributes

    kit = get_decision_kit("rfp_bid")
    session = {}
    original = normalize_option_facts({
        "buildout_cost": {"value": 240000, "source": "user", "evidence": "Buildout cost is $240,000"},
    }, kit=kit)
    update = normalize_option_facts({
        "build_out_cost": {"value": 320000, "source": "user", "evidence": "Build-out is now $320,000"},
    }, kit=kit)
    store_option_attributes(session, "stable-option", original, "Option A")
    store_option_attributes(session, "stable-option", update, "Option A")

    current = session["option_attributes_by_key"]["stable-option"]
    assert set(current) == {"build_out_cost"}
    assert current["build_out_cost"]["value"] == 320000
    assert session["option_attribute_history_by_key"]["stable-option"][0]["previous"]["value"] == 240000


def test_year_one_revenue_aliases_share_one_canonical_field():
    from app.decision_facts import normalize_option_facts

    single = normalize_option_facts({
        "projected_first_year_revenue": {
            "value": "$1.2M", "source": "user", "evidence": "Revenue is $1.2M.",
        },
    })
    batch = normalize_option_facts({
        "projected_year1_revenue": {
            "value": "$1.2M", "source": "user", "evidence": "Revenue is $1.2M.",
        },
    })
    assert single == batch
    assert set(single) == {"projected_first_year_revenue"}


def test_scoring_fingerprint_ignores_thread_local_option_identity():
    import hashlib
    from app.decision_fingerprint import scoring_fingerprint
    from app.decision_state import canonical_decision_state, state_is_reusable

    common = {
        "attributes": {"revenue": {"value": 1_000_000, "source": "user"}},
        "rubric": {"approval_status": "approved", "criteria": [
            {"key": "fit", "label": "Fit", "weight": 1.0},
        ]},
        "objective": "balanced", "decision_kit": None,
        "decision_kit_version": None,
    }
    assert scoring_fingerprint(option_key="opt-one", option_name="Boulder", **common) == scoring_fingerprint(
        option_key="opt-another-thread", option_name="  BOULDER  ", **common,
    )
    assert scoring_fingerprint(option_key="opt-one", option_name="Boulder", **common) != scoring_fingerprint(
        option_key="opt-one", option_name="Boulder expansion", **common,
    )
    assert scoring_fingerprint(option_key="opt-one", option_name="Boulder expansion", **common) == scoring_fingerprint(
        option_key=None, option_name=" boulder   EXPANSION ", **common,
    )
    assert scoring_fingerprint(option_key="opt-one", **common) != scoring_fingerprint(
        option_key="opt-two", **common,
    )
    changed = {**common, "attributes": {
        "revenue": {"value": 2_000_000, "source": "user"},
    }}
    assert scoring_fingerprint(option_key="opt-one", **common) != scoring_fingerprint(
        option_key="opt-one", **changed,
    )

    assert scoring_fingerprint(option_key="Boulder", **common) != scoring_fingerprint(
        option_key=None, option_name="Boulder", **common,
    )
    changed_rubric = {**common, "rubric": {**common["rubric"], "criteria": [
        {"key": "fit", "label": "Fit", "weight": 0.5},
        {"key": "cost", "label": "Cost", "weight": 0.5},
    ]}}
    assert scoring_fingerprint(option_key="opt-one", option_name="Boulder", **common) != scoring_fingerprint(
        option_key="opt-one", option_name="Boulder", **changed_rubric,
    )
    assert not state_is_reusable(canonical_decision_state(**common))

    # Old persisted hashes did not establish which name was actually judged.
    legacy_state = canonical_decision_state(option_key="opt-one", option_name="Boulder", **common)
    legacy_state["schema_version"] = 2
    legacy_state.pop("option_identity")
    legacy_hash = hashlib.sha256(json.dumps(
        legacy_state, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str,
    ).encode()).hexdigest()
    assert scoring_fingerprint(option_key="opt-one", option_name="Boulder", **common) != legacy_hash


def test_batch_reuses_the_org_judgment_for_identical_canonical_state(app, monkeypatch):
    from app.decision_fingerprint import scoring_fingerprint
    from app.decision_facts import normalize_option_facts
    from app.routes import strategy

    attributes = normalize_option_facts({
        "projected_first_year_revenue": {
            "value": 1_200_000, "source": "user", "evidence": "Revenue is $1.2M.",
        },
    })
    rubric = {"approval_status": "approved", "criteria": [
        {"key": "fit", "label": "Fit", "weight": 1.0},
    ]}
    source_card = {
        "jaspen_score": 63, "score_category": "Good",
        "dimensions": {"fit": {
            "score": 63, "raw_score": 63, "confidence": "medium",
            "evidence": ["Revenue is $1.2M."],
        }},
        "attributes": attributes,
    }
    expected = scoring_fingerprint(
        option_key="single-thread-key", option_name="Boulder",
        attributes=attributes, rubric=rubric, objective="balanced",
        decision_kit=None, decision_kit_version=None,
    )
    scored_names = []

    def score(*args, **kwargs):
        scored_names.append(kwargs["option_name"])
        return {**source_card, "jaspen_score": 48}, {"total_tokens": 2}

    monkeypatch.setattr(strategy, "_generate_jaspen_scorecard", score)

    cards, _ = strategy._generate_batch_scorecards(
        None,
        [
            {"name": "Boulder", "option_key": "different-batch-key", "attributes": attributes},
            {"name": "Boulder expansion", "option_key": "other-option-key", "attributes": attributes},
        ],
        rubric=rubric, strategy_objective="balanced",
        evidence_corpus="Boulder: Revenue is $1.2M.", llm_model="test",
        reuse_lookup=lambda fingerprint, _state: dict(source_card) if fingerprint == expected else None,
    )

    assert cards[0]["jaspen_score"] == 63
    assert cards[0]["reused_stored_result"] is True
    assert cards[0]["decision_fingerprint"] == expected

    assert scored_names == ["Boulder expansion"]
    assert cards[1]["decision_fingerprint"] != expected
    assert not cards[1].get("reused_stored_result")
    assert cards[1]["jaspen_score"] == 48


def test_one_weighted_criterion_is_a_complete_custom_scoring_contract(app, monkeypatch):
    from app.routes import strategy

    captured = {}
    def reply(messages, **kwargs):
        captured['prompt'] = messages[0]['content']
        return json.dumps({
            'name': 'Focused option',
            'dimensions': {
                'delivery_fit': {
                    'score': 72,
                    'confidence': 'medium',
                    'source': 'conversation',
                    'rationale': 'The team stated the delivery evidence.',
                    'evidence': ['delivery evidence'],
                    'what_would_improve': None,
                },
            },
            'gates': [],
            'key_insights': [],
            'top_risks': [],
            'recommendations': [],
            'assumptions': [],
        }), {'provider': 'test'}

    monkeypatch.setattr(strategy, '_strategy_generate_reply', reply)
    result = strategy._generate_jaspen_scorecard(
        None,
        'Focused option',
        'ignored',
        rubric={'criteria': [
            {'key': 'delivery_fit', 'label': 'Delivery fit', 'weight': 1.0},
        ]},
        evidence_corpus='delivery evidence',
    )

    assert result['rubric']['criteria'][0]['key'] == 'delivery_fit'
    assert set(result['dimensions']) == {'delivery_fit'}
    assert 'Scoring mode: CUSTOM RUBRIC' in captured['prompt']
    assert 'Delivery fit (100%)' in captured['prompt']


def test_user_defined_single_criterion_is_approved_without_confirmation(app, test_user):
    from app.routes import ai_agent as agent

    result = agent._execute_mutation_tool(
        'set_scoring_rubric',
        {
            'criteria': [{'label': 'Price', 'weight': 100}],
            'criteria_source': 'user',
            'user_request_quote': 'Score only on Price',
        },
        user=test_user, user_id=test_user.id, thread_id='single-user-rubric',
        user_message='Score only on Price.',
    )

    assert result['ok'] is True
    assert result['rubric']['approval_status'] == 'approved'
    assert result.get('confirmation_required') is not True
    weighted = [item for item in result['rubric']['criteria'] if not item.get('gate')]
    assert len(weighted) == 1
    assert weighted[0]['key'] == 'price'
    assert weighted[0]['weight'] == 1.0
    assert agent._guard_mutation_tool(
        'generate_scorecard', user_turn_count=1, mutations_this_turn=0,
        user_message='Score only on Price.', user_request_quote='Score only on Price',
        session={'scoring_rubric': result['rubric']},
    ) is None


def test_jaspen_proposed_single_criterion_requires_approved_confirmation(app, test_user, monkeypatch):
    from app.routes import ai_agent as agent
    from app.routes.sessions import load_user_sessions, save_user_sessions

    thread_id = 'single-proposed-rubric'
    assert save_user_sessions(test_user.id, {thread_id: {
        'session_id': thread_id,
        'decision_kit': 'rfp_bid',
        'decision_kit_version': 1,
    }})
    result = agent._execute_mutation_tool(
        'set_scoring_rubric',
        {
            'criteria': [{'label': 'Price', 'weight': 100}],
            'criteria_source': 'jaspen',
        },
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message='I suggest price as the criterion.',
    )

    assert result['confirmation_required'] is True
    assert result['code'] == 'single_criterion_confirmation_required'
    assert result['confirmation'] == (
        'You’ve chosen one criterion: Price. Score on Price alone, or add another criterion?'
    )
    assert [item['label'] for item in result['rubric']['criteria'] if not item.get('gate')] == ['Price']
    assert any(item.get('gate') for item in result['rubric']['criteria'])
    assert result['actions'][0]['label'] == 'Score on Price alone'

    sessions = load_user_sessions(test_user.id)
    agent._apply_rubric_action_to_session(sessions[thread_id], [{'result': result}])
    assert save_user_sessions(test_user.id, sessions)

    confirmation = 'Score on Price alone'
    approved = agent._execute_mutation_tool(
        'approve_presented_rubric',
        {'user_request_quote': confirmation, 'version': result['artifact']['data']['version']},
        user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_message=confirmation,
    )
    assert approved['ok'] is True
    assert approved['rubric']['approval_status'] == 'approved'
    assert agent._guard_mutation_tool(
        'generate_scorecard', user_turn_count=2, mutations_this_turn=0,
        user_message=confirmation, user_request_quote=confirmation,
        session={'scoring_rubric': approved['rubric']},
    ) is None

    monkeypatch.setattr(agent, '_execute_mutation_tool', lambda *args, **kwargs: {
        'ok': True,
        'tool': 'generate_scorecard',
        'confirmation': 'Price-only scorecard created.',
    })
    scored, _ = agent._execute_local_tool(
        'generate_scorecard', {
            'name': 'Option A',
            'idea_description': 'Evaluate Option A on Price alone.',
            'user_request_quote': confirmation,
        },
        readiness={}, user=test_user, user_id=test_user.id, thread_id=thread_id,
        user_turn_count=2, mutations_this_turn=0, user_message=confirmation,
        session={'scoring_rubric': approved['rubric']},
    )
    assert scored['ok'] is True
