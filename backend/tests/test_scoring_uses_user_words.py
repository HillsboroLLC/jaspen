"""The judge reads what the user said, not only what was saved from it.

People often answer by topic, giving several options' figures on one line.
Every scoring path must show the judge those lines for every option.
"""

import json

import pytest

from app.decision_facts import (
    option_fact_text,
    option_quotable_text,
)

STAY, RIVERSIDE, SHARED = "Keep the lease (current)", "Riverside unit", "Shared kitchen"
NAMES = [STAY, RIVERSIDE, SHARED]
TOPIC_LINES = [
    "- Hours: I think about 40 a week at Riverside and about 45 in the shared one.",
    "- Running costs (power, water, cleaning): about $9,000 a year now, about $2,500 Riverside, about $5,000 shared.",
    "- Savings: about four months of expenses.",
    "- Growth: I'd like to keep growing, but evenings at home matter more right now.",
]
MESSAGE = "\n".join([
    "Here's what I know so far:",
    "- Where I am now: $3,100 rent. About 55 hours a week.",
    "- The Riverside place: $2,400 rent, starting in six weeks. It's a newer landlord.",
    "- Shared: I haven't asked yet. My guess is they'd offer three days, maybe at $1,900.",
    *TOPIC_LINES,
    "",
    "Can you score all three?",
])
ASSUMED = {"landlord_stability": {
    "value": "established, known", "source": "assumed", "evidence": "same current landlord",
    "assumption": {"basis": None, "bounds": None, "affects": []},
}}
RUBRIC = {"approval_status": "approved", "criteria": [
    {"key": "money", "label": "Money", "weight": 0.5},
    {"key": "time", "label": "Time", "weight": 0.5},
]}


def judge(monkeypatch, evidence):
    """Record each prompt; cite the same quotes for every criterion."""
    from app.routes import strategy
    prompts = {}

    def reply(messages, **_kwargs):
        prompt = messages[0]["content"]
        prompts[prompt.split("Option: ", 1)[1].split("\n", 1)[0]] = prompt
        return json.dumps({"dimensions": {key: {
            "score": 70, "confidence": "medium", "source": "conversation", "rationale": "Stated.", "evidence": evidence,
        } for key in ("money", "time")}, "gates": []}), {"provider": "test", "total_tokens": 1}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", reply)
    return strategy, prompts


def source_text(prompt):
    return prompt.split('quote ONLY from here):\n"""\n', 1)[1].split('\n"""', 1)[0]


@pytest.mark.parametrize("attributes", [{}, ASSUMED], ids=["nothing saved", "one assumed value saved"])
def test_every_option_is_judged_on_the_shared_topic_lines(app, monkeypatch, attributes):
    quote = TOPIC_LINES[1][2:]
    strategy, prompts = judge(monkeypatch, [quote])
    note = {"label": "Rent now", "value": "$3,100", "source": "user", "evidence": "$3,100 rent"}
    ideas = [{"name": name, "attributes": attributes, "context_notes": [note]} for name in NAMES]

    cards, _ = strategy._generate_batch_scorecards(
        None, ideas, rubric=RUBRIC, evidence_corpus=MESSAGE, llm_model="test",
    )

    assert set(prompts) == set(NAMES)
    for name, card in zip(NAMES, cards):
        assert source_text(prompts[name]) == MESSAGE
        assert f"you are judging only {json.dumps(name)}" in prompts[name]
        assert all(json.dumps(other) in prompts[name] for other in NAMES)
        assert "not an independent input" not in prompts[name]
        # The shared line is accepted as this option's evidence.
        for key in ("money", "time"):
            assert card["dimensions"][key]["score"] == 70
            assert card["dimensions"][key]["evidence_references"][0]["excerpt"] == quote


def test_single_and_batch_scoring_send_the_same_prompt(app, monkeypatch):
    strategy, prompts = judge(monkeypatch, ["$2,400 rent"])
    strategy._generate_batch_scorecards(
        None, [{"name": name, "attributes": ASSUMED} for name in NAMES],
        rubric=RUBRIC, evidence_corpus=MESSAGE, llm_model="test",
    )
    batch = prompts[RIVERSIDE]
    strategy._generate_jaspen_scorecard(
        None, "A summary the assistant wrote", "test", rubric=RUBRIC, evidence_corpus=MESSAGE,
        attributes=ASSUMED, option_name=RIVERSIDE, other_option_names=NAMES,
    )
    assert prompts[RIVERSIDE] == batch
    assert "A summary the assistant wrote" not in batch


def test_words_jaspen_wrote_for_an_assumption_are_not_the_users_evidence(app, monkeypatch):
    strategy, prompts = judge(monkeypatch, ["same current landlord"])
    card = strategy._generate_jaspen_scorecard(
        None, STAY, "test", rubric=RUBRIC, evidence_corpus=MESSAGE, attributes=ASSUMED, option_name=STAY,
    )
    assert "same current landlord" not in source_text(prompts[STAY])
    assert not card["dimensions"]["money"].get("evidence_references")


def test_saved_facts_from_elsewhere_are_added_to_the_users_words(app, monkeypatch):
    strategy, prompts = judge(monkeypatch, ["Lease term: 24 months"])
    card = strategy._generate_jaspen_scorecard(
        None, RIVERSIDE, "test", rubric=RUBRIC, evidence_corpus=MESSAGE, option_name=RIVERSIDE,
        attributes={
            "lease_term": {"value": "24 months", "source": "document", "evidence": "Lease term: 24 months"},
            "rent": {"value": 2400, "source": "user", "evidence": "$2,400 rent"},
        },
    )
    assert source_text(prompts[RIVERSIDE]) == f"{MESSAGE}\nLease term: 24 months"
    assert card["dimensions"]["money"]["evidence_references"]


TWO_OPTION_LAYOUTS = {
    "one paragraph": "Option A: Alpha. Price $11M. Option B: Beta. Price $22M. Surety declined.",
    "one line each": "Alpha: Price $11M.\nBeta: Price $22M. Surety declined.",
    "nested bullets": "- Alpha:\n  - Price $11M.\n- Beta:\n  - Price $22M.\n\n  - Surety declined.",
    "labels": "Option A: Alpha\nPrice $11M.\nOption B: Beta\nPrice $22M.\nSurety declined.",
    "labels, spaced": "Vendor A: Alpha\n\nPrice $11M.\n\nVendor B: Beta\n\nPrice $22M.\n\nSurety declined.",
    "markdown": "## Alpha\nPrice $11M.\n\n## Beta\nPrice $22M.\n\n### Bonding\nSurety declined.",
    "bold": "**Alpha**\n- Price $11M.\n\n**Beta**\n- Price $22M.\n\n- Surety declined.",
    "bare names": "Alpha\nPrice $11M.\n\nBeta\nPrice $22M.\n\nSurety declined.",
    "numbered details": "1. Alpha\nPrice $11M.\n\n2. Beta\n1. Price: $22M.\n2. Bonding: Surety declined.",
    "other option mentioned": "Alpha\nPrice $11M.\n\nBeta\nPrice $22M.\nAlpha is cheaper.\nSurety declined.",
    "windows line ends": "Alpha\r\nPrice $11M.\r\n\r\nBeta\r\nPrice $22M.\r\n\r\nSurety declined.",
}
GATED = {"approval_status": "approved", "criteria": [
    {"key": "money", "label": "Money", "weight": 1.0},
    {"key": "bond", "label": "Bonding available", "gate": True, "gate_rule": "Surety must approve"},
]}


@pytest.mark.parametrize("text", TWO_OPTION_LAYOUTS.values(), ids=TWO_OPTION_LAYOUTS)
def test_another_options_own_passage_is_never_credited(app, monkeypatch, text):
    names = ["Alpha", "Beta"]
    alpha, beta = (option_quotable_text(text, name, names) for name in names)
    assert "$11M" in alpha and "$22M" not in alpha and "Surety declined" not in alpha
    assert "$22M" in beta and "Surety declined" in beta and "$11M" not in beta

    # Through the real scoring function, with a judge that quotes Beta's fact for both.
    from app.routes import strategy
    prompts = []

    def reply(messages, **_kwargs):
        prompts.append(messages[0]["content"])
        return json.dumps({
            "dimensions": {"money": {"score": 20, "confidence": "high", "source": "conversation",
                                     "rationale": "Surety declined.", "evidence": ["Surety declined."]}},
            "gates": [{"key": "bond", "status": "fail", "evidence": ["Surety declined."], "basis": "Surety declined."}],
        }), {"provider": "test", "total_tokens": 1}

    monkeypatch.setattr(strategy, "_strategy_generate_reply", reply)
    cards, _ = strategy._generate_batch_scorecards(
        None, [{"name": name, "attributes": {}} for name in names], rubric=GATED, evidence_corpus=text, llm_model="test")
    assert all(source_text(prompt) == text for prompt in prompts)
    results = [(card["gates"][0]["status"].lower(), card["dimensions"]["money"]["score"],
                bool(card["dimensions"]["money"].get("evidence_references"))) for card in cards]
    assert results == [("unknown", 45, False), ("fail", 20, True)]


@pytest.mark.parametrize("text", [
    "Alpha: $11M.\nBeta: $22M.\nWe start in June.",
    "- Alpha\n  - $11M\n- Beta\n  - $22M\n- Start: We start in June.",
    "- Alpha\n  - $11M\n- Beta\n  - $22M\n\nWe start in June.",
    "## Alpha\n$11M\n## Beta\n$22M\n## Timeline\nWe start in June.",
    "Option A: Alpha. $11M.\nOption B: Beta. $22M.\n\nWe start in June.",
    "My options:\n- Alpha\n- Beta\n\nWe start in June.",
    "Alpha\nBeta\n\nWe start in June.",
    "Beta: 45 hours, Alpha: 40 hours. We start in June.",
], ids=["entries", "sibling bullet", "after bullets", "same-level heading", "after labels", "bulleted list", "plain list", "shared line"])
def test_shared_words_after_another_options_stay_quotable(text):
    for name in ("Alpha", "Beta"):
        assert "We start in June." in option_quotable_text(text, name, ["Alpha", "Beta"])


def test_shared_words_with_no_heading_after_a_section_are_left_out():
    """They read exactly like the option's own, so no quote is better than a wrong one."""
    text = "Alpha\n$11M\n\nBeta\n$22M\n\nWe start in June."
    assert "June" not in option_quotable_text(text, "Alpha", ["Alpha", "Beta"])
    assert "June" in option_quotable_text(text, "Beta", ["Alpha", "Beta"])


def test_answering_with_an_options_name_does_not_claim_later_messages():
    from app.decision_facts import user_words
    text = user_words([{"role": "user", "content": content} for content in (
        "Beta", "We start in June.", "Beta\n\n\n \nSurety declined.", "Budget is $30M.")])
    kept = option_quotable_text(text, "Alpha", ["Alpha", "Beta"])
    assert "We start in June." in kept and "Budget is $30M." in kept
    assert "Surety declined" not in kept


def test_shared_lines_after_an_options_line_stay_quotable():
    text = "Hybrid: I haven't asked.\nHours: 40 remote, 45 hybrid.\n\nBoth must start in June.\nBeyond hybrid: 2 days."
    kept = option_quotable_text(text, "Remote", ["Remote", "Hybrid"])
    assert "I haven't asked" not in kept
    assert "Hours: 40 remote, 45 hybrid." in kept
    assert "Both must start in June." in kept
    # A longer name that contains a shorter one stays its own option.
    assert option_quotable_text(MESSAGE, RIVERSIDE, NAMES) == MESSAGE
    assert "$5" in option_quotable_text("Boulder: $5.", "Boulder", ["Boulder", "Boulder expansion"])
    assert "$5" not in option_quotable_text("Boulder: $5.", "Boulder expansion", ["Boulder", "Boulder expansion"])


def test_fact_extraction_still_reads_only_the_options_own_words():
    corpus = "Aurora has a 25% win probability. Commerce City has a 40% win probability."
    assert option_fact_text(corpus, "Aurora", ["Aurora", "Commerce City"]) == "Aurora has a 25% win probability."


def test_cards_scored_before_the_judge_read_everything_are_not_reused():
    from app.decision_fingerprint import scoring_fingerprint
    common = dict(option_key="a", option_name="A", attributes=ASSUMED, rubric=RUBRIC, objective="balanced",
                  decision_kit=None, decision_kit_version=None)
    assert scoring_fingerprint(**common) != scoring_fingerprint(**common, methodology_version="2")
