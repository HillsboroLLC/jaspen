"""An assumed value reads as words wherever a scorecard is shown, sent or exported."""

from app.decision_facts import apply_assumption_confidence_caps, assumption_statement

ASSUMED = {"landlord_stability": {
    "value": "established, known", "source": "assumed", "evidence": "same current landlord",
    "assumption": {"basis": None, "bounds": None, "affects": []},
}}


def test_an_assumed_fact_is_listed_in_words(app):
    from app.routes import strategy
    card = apply_assumption_confidence_caps({"dimensions": {}, "assumptions": ["Demand holds."]}, ASSUMED)
    line = "Landlord Stability: established, known (assumed)"
    assert card["assumptions"] == ["Demand holds.", line]
    assert card["assumption_register"][0]["field"] == "landlord_stability"
    # Saved cards hold the record, or its printed form.
    record = card["assumption_register"][0]
    assert assumption_statement(record) == assumption_statement(str(record)) == line
    assert strategy._normalize_scorecard_payload({"assumptions": [str(record)]})["assumptions"] == [line]


def test_saved_records_are_readable_in_email_and_to_the_assistant(app):
    from app.decision_asset_email_service import _build_summary
    from app.routes.ai_agent import _scorecard_summary_for_model
    printed = "{'field': 'landlord_stability', 'value': 'known', 'basis': None, 'bounds': None, 'affects': []}"
    card = {"project_name": "A", "jaspen_score": 50, "assumptions": [printed]}
    expected = ["Landlord Stability: known (assumed)"]
    assert _build_summary({}, card, [card])["assumptions"] == expected
    assert _scorecard_summary_for_model(card)["assumptions"] == expected
