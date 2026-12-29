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


@pytest.mark.parametrize("text", [
    "Option A: Alpha. Price $11M. Option B: Beta. Price $22M. Surety declined.",
    "Alpha: Price $11M.\nBeta: Price $22M. Surety declined.",
    "- Alpha: Price $11M.\n- Beta:\n  - Price $22M.\n  - Surety declined.",
    "Option A: Alpha\nPrice $11M.\nOption B: Beta\nPrice $22M.\nSurety declined.",
])
def test_another_options_own_passage_is_never_credited(app, monkeypatch, text):
    strategy, prompts = judge(monkeypatch, ["Surety declined."])
    card = strategy._generate_jaspen_scorecard(
        None, "Alpha", "test", rubric=RUBRIC, evidence_corpus=text, option_name="Alpha", other_option_names=["Alpha", "Beta"],
    )
    assert source_text(prompts["Alpha"]) == text
    assert not card["dimensions"]["money"].get("evidence_references")
    assert "$22M" not in option_quotable_text(text, "Alpha", ["Alpha", "Beta"])
    assert "$11M" in option_quotable_text(text, "Alpha", ["Alpha", "Beta"])
    assert "$22M" in option_quotable_text(text, "Beta", ["Alpha", "Beta"])


def test_shared_lines_after_an_options_line_stay_quotable():
    text = "Hybrid: I haven't asked.\nHours: 40 remote, 45 hybrid.\n\nBoth must start in June.\nBeyond hybrid: 2 days."
    kept = option_quotable_text(text, "Remote", ["Remote", "Hybrid"])
    assert "I haven't asked" not in kept
    assert "Hours: 40 remote, 45 hybrid." in kept
    assert "Both must start in June." in kept
    # A longer name that contains a shorter one stays its own option.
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
