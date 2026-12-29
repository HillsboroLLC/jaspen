"""Every scoring entry point gives the judge the user's whole message."""

import pytest

from tests.test_decision_flow_stabilization import mock_accounting, modules, seed_thread
from tests.test_scoring_uses_user_words import ASSUMED, MESSAGE, NAMES, RIVERSIDE, RUBRIC, TOPIC_LINES, judge, source_text


def seed(user, thread_id, message=MESSAGE, *, attributes=ASSUMED):
    from app.decision_state import resolve_option_key, store_option_attributes
    from app.routes.sessions import load_user_sessions, save_user_sessions
    seed_thread(user, thread_id)
    sessions = load_user_sessions(user.id)
    session = sessions[thread_id]
    session["chat_history"] = [{"role": "user", "content": message}]
    session["scoring_rubric"] = RUBRIC
    session["scorecard_queue"] = [{"name": name, "description": name, "attributes": attributes} for name in NAMES]
    for name in NAMES:
        store_option_attributes(session, resolve_option_key(session, name), attributes, name)
    assert save_user_sessions(user.id, sessions)


@pytest.mark.parametrize("path", ["score-next", "score-batch"])
def test_the_whole_message_reaches_the_judge(client, app, db, test_user, auth_headers, monkeypatch, path):
    mock_accounting(monkeypatch)
    _strategy, prompts = judge(monkeypatch, [TOPIC_LINES[1][2:]])
    seed(test_user, "topic-lines")
    for name in (NAMES if path == "score-next" else [None]):
        response = client.post(f"/api/v1/strategy/threads/topic-lines/{path}", headers=auth_headers,
                               json={"name": name} if name else {})
        assert response.status_code == 200, response.get_json()
    assert set(prompts) == set(NAMES)
    for prompt in prompts.values():
        assert source_text(prompt) == MESSAGE
    from app.models import Scorecard
    cards = Scorecard.query.filter_by(thread_id="topic-lines").all()
    assert len(cards) == 3
    assert all(card.data["dimensions"]["money"]["score"] == 70 for card in cards)


def say(user, thread_id, *messages):
    from app.routes.sessions import load_user_sessions, save_user_sessions
    sessions = load_user_sessions(user.id)
    sessions[thread_id]["chat_history"] += [{"role": "user", "content": message} for message in messages]
    assert save_user_sessions(user.id, sessions)


@pytest.fixture
def scorer(app, db, test_user, monkeypatch):
    """Score one option through chat's scoring tool, counting judge and charge calls."""
    mock_accounting(monkeypatch)
    strategy, agent = modules()
    judge(monkeypatch, [TOPIC_LINES[1][2:]])
    calls = []
    generate = strategy._strategy_generate_reply
    monkeypatch.setattr(strategy, "_strategy_generate_reply", lambda *a, **k: (calls.append(1), generate(*a, **k))[1])

    def score(thread_id, **extra):
        before = len(calls)
        result = agent._execute_mutation_tool(
            "generate_scorecard", {"name": RIVERSIDE, "idea_description": RIVERSIDE, **extra},
            user=test_user, user_id=test_user.id, thread_id=thread_id,
        )
        assert result["ok"], result
        return result, len(calls) - before
    return score


def test_a_rescore_is_fresh_only_when_the_user_wrote_something_new(scorer, test_user):
    seed(test_user, "again")
    first, made = scorer("again")
    assert made == 1
    card_id = first["scorecard"]["id"]

    # Pressed again, retried or resumed with nothing new: the saved card, free.
    for _ in range(2):
        same, made = scorer("again", rescore_scorecard_id=card_id)
        assert made == 0 and same["reused_stored_result"] and same["credits_charged"] == 0

    # Something new, then a request to score: one fresh score, even if nothing was saved from it.
    say(test_user, "again", "The Riverside landlord can end the lease with a month's notice.")
    fresh, made = scorer("again", rescore_scorecard_id=card_id)
    assert made == 1 and not fresh.get("reused_stored_result")

    # The request to score is the user's words too, so it counts once. Sent twice, it does not count again.
    say(test_user, "again", "Score it again")
    assert scorer("again", rescore_scorecard_id=card_id)[1] == 1
    say(test_user, "again", "Score it again")
    repeated, made = scorer("again", rescore_scorecard_id=card_id)
    assert made == 0 and repeated["reused_stored_result"]


def test_another_conversations_card_is_returned_only_for_the_same_words(scorer, test_user):
    seed(test_user, "first")
    seed(test_user, "different", MESSAGE.replace("$2,400 rent", "$4,800 rent"))
    seed(test_user, "same")
    assert scorer("first")[1] == 1
    # Same option and saved facts, other words: its own score.
    assert scorer("different")[1] == 1
    # The same words and facts are the same question, so the stored answer stands.
    same, made = scorer("same")
    assert made == 0
    assert same["scorecard"]["reuse_provenance"]["source_session_id"] == "first"


def test_a_card_scored_the_old_way_is_never_returned(scorer, test_user, monkeypatch):
    """The same words typed again in a new conversation must not bring back an old card."""
    from app import decision_state
    seed(test_user, "old")
    seed(test_user, "new")
    with monkeypatch.context() as old:
        real = decision_state.canonical_decision_state
        def as_before(**kwargs):
            state = real(**{**kwargs, "evidence_corpus": None})
            return {**state, "methodology": {**state["methodology"], "version": "2"}}
        old.setattr(decision_state, "canonical_decision_state", as_before)
        old.setattr("app.decision_fingerprint.canonical_decision_state", as_before)
        card, made = scorer("old")
        assert made == 1 and card["scorecard"]["decision_state"]["methodology"]["version"] == "2"
        assert scorer("old", rescore_scorecard_id=card["scorecard"]["id"])[1] == 0
    card_new, made = scorer("new")
    assert made == 1 and card_new["scorecard"]["decision_state"]["methodology"]["version"] == "3"
    # Scoring the old card again gives it that new score, not its old one.
    again, made = scorer("old", rescore_scorecard_id=card["scorecard"]["id"])
    assert made == 0 and again["updated_scorecard"]["decision_state"]["methodology"]["version"] == "3"


def test_a_batch_records_the_words_it_was_scored_on(client, app, db, test_user, auth_headers, monkeypatch):
    """A message sent while a batch runs is new: it was not part of those scores."""
    from app.decision_state import canonical_decision_state
    from app.models import Scorecard
    mock_accounting(monkeypatch)
    strategy, _prompts = judge(monkeypatch, [TOPIC_LINES[1][2:]])
    seed(test_user, "midway")
    generate, sent = strategy._generate_batch_scorecards, []

    def then_the_user_writes(*args, **kwargs):
        result = generate(*args, **kwargs)
        sent.append(True)
        return result
    read = strategy._thread_user_corpus
    monkeypatch.setattr(strategy, "_generate_batch_scorecards", then_the_user_writes)
    monkeypatch.setattr(strategy, "_thread_user_corpus", lambda *a: read(*a) + (" One more thing." if sent else ""))
    assert client.post("/api/v1/strategy/threads/midway/score-batch", headers=auth_headers, json={}).status_code == 200
    expected = canonical_decision_state(evidence_corpus=MESSAGE)["user_text"]
    cards = Scorecard.query.filter_by(thread_id="midway").all()
    assert len(cards) == 3 and {card.data["decision_state"]["user_text"] for card in cards} == {expected}
