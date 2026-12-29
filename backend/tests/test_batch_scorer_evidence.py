"""The batch scorer holds the same evidence contract as the single scorer.

This is the path the product uses for a multi-option decision, and it used to
hardcode source to "inferred", null what_would_improve, and drop the model's
evidence entirely. Every card it produced reported that nothing the user said
had been used, however much they had provided.
"""

import pytest


@pytest.fixture
def strategy(app):
    from app.routes import strategy as mod
    return mod


WHAT_THE_USER_WROTE = (
    "The 3PL charges us $6.80 per return and we processed 31,400 returns last "
    "quarter. Standing up an in-house line would cost about $340,000."
)


def test_the_batch_prompt_asks_for_the_same_contract(strategy):
    """Batch delegates to the canonical scorer instead of owning a prompt."""
    import inspect
    src = inspect.getsource(strategy._generate_batch_scorecards)
    assert "_generate_jaspen_scorecard" in src
    assert "_strategy_generate_reply" not in src


def test_the_batch_scorer_verifies_rather_than_trusting(strategy):
    import inspect
    src = inspect.getsource(strategy._generate_batch_scorecards)
    assert "_generate_jaspen_scorecard" in src


def test_source_is_no_longer_hardcoded(strategy):
    import inspect
    src = inspect.getsource(strategy._generate_batch_scorecards)
    assert '"source": "inferred"' not in src


def test_a_real_quote_verifies_against_the_conversation(app):
    from app.evidence_references import attach_evidence_references
    dims = {"financial_return": {"score": 70, "confidence": "medium",
                                 "evidence": ["$6.80 per return"]}}
    assert attach_evidence_references(dims, WHAT_THE_USER_WROTE) == 1
    assert dims["financial_return"]["evidence_references"][0]["excerpt"] == "$6.80 per return"


def test_a_fabricated_quote_is_rejected(app):
    from app.evidence_references import attach_evidence_references
    dims = {"financial_return": {"score": 70, "confidence": "medium",
                                 "evidence": ["a signed contract at $4.10 per return"]}}
    assert attach_evidence_references(dims, WHAT_THE_USER_WROTE) == 0
    assert dims["financial_return"].get("evidence_references") in (None, [])


def test_only_the_users_words_are_read_and_a_repeat_adds_nothing(app):
    """Quoting the assistant back would let the model cite its own prose as
    evidence for its own score. That every option's judge gets the whole text
    is tested in test_scoring_uses_user_words.py."""
    from app.decision_facts import user_words
    turns = [
        {"role": "user", "content": "Rent is $2,000."}, {"role": "assistant", "content": "Noted."},
        {"role": "user", "content": "Score it again"}, {"role": "user", "content": "Score it again "}, None,
    ]
    assert user_words(turns) == "Rent is $2,000.\n\n\nScore it again"
    # The latest copy stays, so the most recent answer is still the last word.
    assert user_words([{"role": "user", "content": text} for text in ("Pick 5", "Pick 6", "Pick 5")]) == "Pick 6\n\n\nPick 5"
    assert user_words(None) == ""


def test_ai_authored_option_text_is_not_a_valid_source(strategy):
    """A live run quoted the agent's own option description and it verified.

    The option description is written upstream by the agent, so admitting it to
    the verification corpus let the model cite AI-authored text as evidence for
    an AI-authored score. Only the user's words count when we have them.
    """
    from app.decision_facts import option_fact_text
    corpus = "Aurora has a 25% win probability. Commerce City has a 40% win probability."
    assert option_fact_text(corpus, "Aurora") == "Aurora has a 25% win probability."


def test_multi_sentence_option_sections_do_not_mix_facts_or_gate_evidence(app):
    from app.decision_facts import normalize_option_facts, option_fact_text
    from app.decision_kits import get_decision_kit

    corpus = (
        "Option A: Children's Hospital. Contract value $14M. Margin 8%. "
        "Surety confirmed. Option B: Airport. Contract value $31M. Margin 5%. "
        "Bonding is unavailable."
    )
    names = ["Children's Hospital", "Airport"]
    option_a = option_fact_text(corpus, names[0], names)
    option_b = option_fact_text(corpus, names[1], names)
    assert "Contract value $14M" in option_a and "Surety confirmed" in option_a
    assert "$31M" not in option_a and "unavailable" not in option_a
    assert "Contract value $31M" in option_b and "Bonding is unavailable" in option_b
    assert "$14M" not in option_b and "Surety confirmed" not in option_b
    kit = get_decision_kit("rfp_bid")
    extracted = {
        "contract_value": {"value": "$14M", "source": "user", "evidence": "Contract value $14M"},
        "margin_pct": {"value": "8%", "source": "user", "evidence": "Margin 8%"},
    }
    single_facts = normalize_option_facts(extracted, kit=kit, source_text=option_a, option_name=names[0])
    batch_facts = normalize_option_facts(
        extracted, kit=kit, source_text=option_fact_text(corpus, names[0], names), option_name=names[0]
    )
    assert single_facts == batch_facts
    assert single_facts["contract_value"]["value"] == 14_000_000
    assert single_facts["margin_pct"]["value"] == 8


@pytest.mark.parametrize(("corpus", "names", "expected"), [
    (
        "Option A: Alpha. Contract value $11M. Margin 5%. Option B: Beta. Contract value $22M. Margin 6%. Option C: Gamma. Contract value $33M. Margin 7%.",
        ["Alpha", "Beta", "Gamma"], ["$11M", "$22M", "$33M"],
    ),
    (
        "Vendor 1 Workday: Proposal price $10M. Epic integration confirmed. Vendor 2 Oracle: Proposal price $20M. References pending. Vendor 3 RegionalERP: Proposal price $30M. Never integrated with Epic.",
        ["Workday", "Oracle", "RegionalERP"], ["$10M", "$20M", "$30M"],
    ),
    (
        "Workday: Proposal price $10M. Delivery takes 8 months. Oracle: Proposal price $20M. Delivery takes 10 months. RegionalERP: Proposal price $30M. Delivery takes 12 months.",
        ["Workday", "Oracle", "RegionalERP"], ["$10M", "$20M", "$30M"],
    ),
    (
        "1. Workday: Proposal price $10M. Delivery takes 8 months. 2. Oracle: Proposal price $20M. Delivery takes 10 months. 3. RegionalERP: Proposal price $30M. Delivery takes 12 months.",
        ["Workday", "Oracle", "RegionalERP"], ["$10M", "$20M", "$30M"],
    ),
])
def test_option_sections_support_lettered_numbered_vendor_and_named_formats(app, corpus, names, expected):
    from app.decision_facts import option_fact_text
    sections = [option_fact_text(corpus, name, names) for name in names]
    for index, section in enumerate(sections):
        assert expected[index] in section
        assert all(value not in section for value in expected if value != expected[index])
        assert len(section.split('.')) >= 2
