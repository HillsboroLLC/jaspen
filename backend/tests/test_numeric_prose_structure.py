"""W8: the numeric safeguard removes untraceable numbers without breaking the prose."""
import sys

import pytest


def _sanitize(reply, user_message, session=None):
    agent = sys.modules['app.routes.ai_agent']
    return agent._sanitize_assistant_numeric_claims(reply, user_message=user_message, session=session or {})


USER = "We're choosing between a full-time content marketer at about $95K a year and an agency at $6K a month with a 6-month minimum."


def test_lead_in_is_dropped_when_everything_it_introduced_was_removed(app):
    reply = (
        "The two options to score:\n"
        "- Agency over the minimum term: $36K committed.\n"
        "- Hire, fully loaded: $123,500 a year.\n"
        "\n"
        "Note the real cost gap is the switching cost, not the sticker price."
    )
    cleaned = _sanitize(reply, USER)
    assert "$36K" not in cleaned and "$123,500" not in cleaned
    assert "The two options to score" not in cleaned
    assert cleaned == "Note the real cost gap is the switching cost, not the sticker price."


def test_lists_and_paragraphs_keep_their_shape(app):
    reply = (
        "Here's a starter rubric, yours to edit:\n"
        "- Expected pipeline contribution\n"
        "- Speed to first results: 40% weight.\n"
        "- Switching cost if it doesn't work\n"
        "\n"
        "The hire costs about $95K a year. Want me to score both now?"
    )
    cleaned = _sanitize(reply, USER)
    assert cleaned == (
        "Here's a starter rubric, yours to edit:\n"
        "- Expected pipeline contribution\n"
        "- Switching cost if it doesn't work\n"
        "\n"
        "The hire costs about $95K a year. Want me to score both now?"
    )


def test_a_lead_in_on_the_same_line_is_dropped_with_its_removed_content(app):
    cleaned = _sanitize("Quick math: the agency totals $36K over the term. What matters more to you, speed or cost?", USER)
    assert cleaned == "What matters more to you, speed or cost?"


def test_untouched_replies_are_returned_exactly(app):
    reply = "Two paths:\n\n1. Hire for the long game.\n2. Agency for speed."
    assert _sanitize(reply, USER) == reply


def test_lone_calculation_heading_becomes_an_incomplete_reply(app):
    agent = sys.modules['app.routes.ai_agent']
    for heading in ("The math so far (annual):", "**The math so far (annual):**", "## Annual math"):
        assert _sanitize(heading, USER) == ""
    assert agent._unusable_conversation_reply("", [])
    assert not agent._unusable_conversation_reply("", [{"tool": "show_scoring_rubric", "result": {"ok": True}}])


def test_empty_calculation_section_is_removed_after_numeric_filtering(app):
    reply = "The available options carry different risks.\n\n**The math so far (annual):**\n\n- Annual cost: $123,500."
    assert _sanitize(reply, USER) == "The available options carry different risks."


FACTS = "We have three weeks and two technicians. Fuel is one of our costs."


@pytest.mark.parametrize("user,reply", [
    (FACTS, "You have 3 weeks."),
    (FACTS, "Hiring 2 technicians matters most."),
    (FACTS, "That is pursuit cost vs. a 3-week clock."),
    ("We have 3 weeks.", "That is pursuit cost vs. a 3-week clock."),
    (FACTS, "Use what you have, e.g. your 2 technicians, i.e. your own staff."),
    ("We are twenty-five people.", "All 25 people need training."),
    ("It costs a hundred dollars a month.", "At $100 a month, cost is small."),
    ("We can spend twenty-five thousand dollars.", "You can spend up to $25,000."),
    ("We can spend two hundred and fifty thousand dollars on this.", "You can spend $250,000."),
    ("Revenue is one million two hundred thousand dollars.", "Revenue of $1.2M gives you room."),
    ("Our budget is $80k.", "A budget of $80,000 is workable."),
    ("Our margin is ten percent.", "A 10% margin is thin."),
    ("We have a dozen trucks.", "Your 12 trucks can cover it."),
    ("We have two dozen technicians.", "All 24 technicians need training."),
])
def test_the_users_own_figures_survive_in_words_or_digits(app, user, reply):
    assert _sanitize(reply, user) == reply


@pytest.mark.parametrize("user,claim", [
    (FACTS, "Fuel costs rise in 1 year."),
    (FACTS, "Most firms with technicians earn 18%."),
    (FACTS, "Technicians cost 3% more."),
    (FACTS, "Technicians cost $2 more."),
    (FACTS, "Technicians need 3 days."),
    ("We have twenty technicians and five trucks.", "The 25 technicians are ready."),
    ("We can spend twenty-five thousand dollars.", "You can spend $20,000."),
    ("We have three technicians.", "Three hundred firms pay technicians $300."),
    ("We have three thousand customers and need a depot.", "A depot costs $3,000."),
    ("We have three thousand customers and need a depot.", "A depot costs $3K."),
    ("We have forty customers near the depot.", "A depot earns 40%."),
    ("A depot costs three thousand dollars.", "A depot serves 3,000 customers."),
    ("We have half a dozen trucks.", "Your 12 trucks can cover it."),
])
def test_number_words_do_not_back_an_unrelated_figure(app, user, claim):
    assert _sanitize("Reliability matters. " + claim, user) == "Reliability matters."


@pytest.mark.parametrize("reply,delivered", [
    ("Can you hire both technicians within 30 days?", "Can you hire both technicians within [unconfirmed figure] days?"),
    ("Is $50,000 enough, or do you need more?", "Is [unconfirmed figure] enough, or do you need more?"),
    ("Could the next 30 days, at $36K, still work?",
     "Could the next [unconfirmed figure] days, at [unconfirmed figure], still work?"),
    ("Do your 2 technicians need a 6-week course?", "Do your 2 technicians need a [unconfirmed figure]-week course?"),
    ("You have 3 weeks, and most firms take 18%.", "You have 3 weeks, and most firms take [unconfirmed figure]."),
    ("- Your 2 technicians cost $90,000 each.\n- Rent: $12,000.\n- Would 40% down help?",
     "- Your 2 technicians cost [unconfirmed figure] each.\n- Would [unconfirmed figure] down help?"),
])
def test_a_question_or_the_users_fact_stays_readable_without_the_figure(app, reply, delivered):
    assert _sanitize("Reliability matters.\n" + reply, FACTS) == "Reliability matters.\n" + delivered


def test_an_invented_figure_is_still_refused(app):
    assert _sanitize("Reliability matters. Most firms earn 18%.", FACTS) == "Reliability matters."


# ── Counts Jaspen itself holds ──

COUNTED = {
    "option_registry": {"a": {}, "b": {}},
    "scoring_rubric": {"criteria": [{"key": key} for key in ("cost", "speed", "risk")]},
}


@pytest.mark.parametrize("reply", [
    "Which of these 2 options matters more?", "Do you want to change any of the 3 criteria?",
    "Your 2 options are judged on 3 criteria.",
])
def test_a_count_jaspen_holds_is_traceable(app, reply):
    assert _sanitize(reply, "Help me choose.", session=COUNTED) == reply


@pytest.mark.parametrize("reply,delivered", [
    ("Which of these 4 options matters more?", "Which of these [unconfirmed figure] options matters more?"),
    ("Is 3 weeks enough to compare the options?", "Is [unconfirmed figure] weeks enough to compare the options?"),
    ("Do the options cost $2 more?", "Do the options cost [unconfirmed figure] more?"),
])
def test_a_held_count_backs_only_that_count(app, reply, delivered):
    assert _sanitize(reply, "Help me choose.", session=COUNTED) == delivered


def test_the_replys_own_choices_are_counted(app):
    choice = '\n\n[[choice]]\n{"options":[{"label":"Partner"},{"label":"Depot"}],"rubric_requirement":"none"}\n[[/choice]]'
    kept = _sanitize("Which of these 2 options fits better?" + choice, "Help me choose.")
    assert kept.startswith("Which of these 2 options fits better?")
    assert _sanitize("Which of these 3 options fits better?" + choice, "Help me choose.").startswith(
        "Which of these [unconfirmed figure] options")
