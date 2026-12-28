"""One rule decides which version of a scorecard is current (E002).

A scorecard's row is its current version. The project also keeps an older copy
of some cards, which Score fresh and later edits do not touch. Renaming,
selecting, deleting and patching from the menu must act on, and be checked
against, the version the page shows. Everything here goes through the real
endpoints, with the version guard the page sends (JaspenChat
buildScorecardConcurrencyGuard); only the scoring model is stubbed.
"""
import copy

import pytest

from tests.test_decision_flow_stabilization import mock_accounting, modules, seed_thread

NAME_FIELDS = {"name", "project_name", "label", "initiative_name", "display_overrides"}
TID = "current-version"
URL = f"/api/v1/strategy/threads/{TID}"


class Page:
    """The project as an open page sees it."""

    def __init__(self, client, headers):
        self.client, self.headers = client, headers
        self.reload()

    def reload(self):
        self.bundle = self.client.get(f"{URL}/bundle", headers=self.headers).get_json()
        self.cards = {card["id"]: card for card in self.bundle["scorecard_snapshots"]}
        return self

    def guard(self, card_id):
        selected = self.bundle["selected_scorecard_id"]
        if selected not in self.cards:
            selected = self.bundle["baseline_scorecard"]["id"]
        card = self.cards[card_id]
        revision = next(card[key] for key in ("createdAt", "updated_at", "timestamp") if card.get(key) is not None)
        return {"expected_selected_scorecard_id": selected, "expected_snapshot_id": card_id,
                "expected_snapshot_revision": str(revision)}

    def rename(self, card_id, label="New name"):
        return self.client.patch(f"{URL}/scorecard-snapshots/{card_id}", headers=self.headers,
                                 json={"label": label, **self.guard(card_id)})

    def select(self, card_id):
        return self.client.patch(f"{URL}/scorecard-snapshots/{card_id}", headers=self.headers,
                                 json={"active": True, **self.guard(card_id)})

    def delete(self, card_id):
        return self.client.delete(f"{URL}/scorecard-snapshots/{card_id}", headers=self.headers,
                                  query_string=self.guard(card_id))

    def patch(self, card_id, **fields):
        return self.client.patch(f"{URL}/scorecard-patch", headers=self.headers,
                                 json={**fields, "selected_scorecard_id": card_id, **self.guard(card_id)})


@pytest.fixture
def project(app, client, db, test_user, auth_headers, monkeypatch):
    """Two options, scored 40 through the queue."""
    from app.routes.sessions import load_user_sessions, save_user_sessions

    strategy, agent = modules()
    test_user.subscription_plan = "team"
    db.session.commit()
    seed_thread(test_user, TID)
    mock_accounting(monkeypatch)
    model = {"score": 40}

    def score(*_args, **_kwargs):
        value = model["score"]
        return {"jaspen_score": value, "component_scores": dict.fromkeys(
            ("financial_health", "operational_efficiency", "market_position", "execution_readiness"), value,
        ), "dimensions": {
            key: {"score": value, "confidence": "high", "rationale": f"Reason at {value}"} for key in ("fit", "cost")
        }}, {"provider": "test", "input_tokens": 1, "output_tokens": 1}

    monkeypatch.setattr(strategy, "_generate_jaspen_scorecard", score)

    def weights(fit, cost):
        sessions = load_user_sessions(test_user.id)
        sessions[TID]["scoring_rubric"] = {"approval_status": "approved", "criteria": [
            {"key": "fit", "label": "Fit", "weight": fit}, {"key": "cost", "label": "Cost", "weight": cost}]}
        assert save_user_sessions(test_user.id, sessions)

    weights(0.6, 0.4)
    sessions = load_user_sessions(test_user.id)
    sessions[TID]["chat_history"] = [{"role": "user", "content": "Compare Alpha site and Beta site."}]
    sessions[TID]["scorecard_queue"] = [
        {"name": "Alpha site", "description": "Open Alpha"}, {"name": "Beta site", "description": "Open Beta"}]
    assert save_user_sessions(test_user.id, sessions)
    ids = []
    for name in ("Alpha site", "Beta site"):
        scored = client.post(f"{URL}/score-next", headers=auth_headers, json={"name": name}).get_json()
        assert scored["ok"], scored
        ids.append(scored["scorecard"]["id"])

    def fresh(card_id):
        model["score"] = 80
        scored = client.post(f"{URL}/score-next", headers=auth_headers,
                             json={"force_fresh": True, "scorecard_id": card_id}).get_json()
        assert scored["ok"], scored

    def new_criteria(card_id):
        weights(0.2, 0.8)
        fresh(card_id)

    def chat_edit(card_id):
        with app.test_request_context(headers=auth_headers):
            assert agent._execute_mutation_tool(
                "patch_scorecard", {"executive_summary": "Edited in chat"}, user=test_user, user_id=test_user.id,
                thread_id=TID, view_context={"active_scorecard_id": card_id})["ok"]

    def workspace_edit(card_id):
        assert client.patch(f"{URL}/scorecards/{card_id}/overrides", headers=auth_headers,
                            json={"display_overrides": {"accent_color": "#123456"}}).status_code == 200

    def adopt(card_id):
        scenario = next(item for item in Page(client, auth_headers).bundle["scenarios"]
                        if item["scenario_id"] == card_id)
        assert client.post(f"/api/v1/strategy/scenarios/{card_id}/adopt", headers=auth_headers, json={
            "thread_id": TID, "expected_updated_at": scenario["updated_at"]}).status_code == 200

    return {"ids": ids, "adopt": adopt, "page": lambda: Page(client, auth_headers), "changes": {
        "fresh": (fresh, lambda card: card["jaspen_score"] == 80
                  and card["dimensions"]["fit"]["rationale"] == "Reason at 80"),
        "criteria": (new_criteria, lambda card: [
            item["weight"] for item in card["scoring_rubric"]["criteria"]] == [0.2, 0.8]),
        "chat": (chat_edit, lambda card: card["executive_summary"] == "Edited in chat"),
        "workspace": (workspace_edit, lambda card: card["display_overrides"]["accent_color"] == "#123456"),
    }}


@pytest.mark.parametrize("change", ["fresh", "criteria", "chat", "workspace"])
@pytest.mark.parametrize("which", ["first", "second", "adopted"])
def test_a_menu_rename_changes_only_the_name(project, which, change):
    card_id = project["ids"][0 if which == "first" else 1]
    if which == "adopted":
        project["adopt"](card_id)
    make, holds = project["changes"][change]
    make(card_id)
    page = project["page"]()
    before = copy.deepcopy(page.cards)
    assert holds(before[card_id])

    renamed = page.rename(card_id)
    assert renamed.status_code == 200, renamed.get_json()
    assert renamed.get_json()["selected_scorecard_id"] == page.bundle["selected_scorecard_id"]
    after = page.reload().cards
    card = after.pop(card_id)
    old = before.pop(card_id)
    assert holds(card)
    assert {card[key] for key in ("name", "project_name", "label", "initiative_name")} == {"New name"}
    assert card["display_overrides"] == {**(old.get("display_overrides") or {}), "title": "New name"}
    assert {key: card.get(key) for key in old if key not in NAME_FIELDS} == {
        key: old[key] for key in old if key not in NAME_FIELDS}
    assert after == before


def test_the_menu_acts_on_the_version_the_page_shows(project):
    """Select, edit and delete a second option after a fresh score, each with the page's guard."""
    first, second = project["ids"]
    project["changes"]["fresh"][0](second)
    page = project["page"]()
    selected = page.select(second)
    assert selected.status_code == 200, selected.get_json()
    assert selected.get_json()["snapshot"]["jaspen_score"] == 80
    assert page.reload().bundle["selected_scorecard_id"] == second

    edited = page.patch(second, executive_summary="Edited summary")
    assert edited.status_code == 200, edited.get_json()
    copy_card = edited.get_json()["updated_scorecard"]
    assert (copy_card["id"], copy_card["name"], copy_card["jaspen_score"]) == (f"{second}__edited", "Beta site", 80)

    deleted = page.reload().delete(second)
    assert deleted.status_code == 200, deleted.get_json()
    assert set(page.reload().cards) == {first, f"{second}__edited"}


def test_an_out_of_date_version_is_still_refused(project):
    first, second = project["ids"]
    page = project["page"]()
    assert page.patch(first, executive_summary="One").status_code == 200
    edited = f"{first}__edited"
    stale = project["page"]()
    assert page.reload().patch(edited, executive_summary="Two").status_code == 200
    # Another tab replaced this version, selected another card, or deleted this one.
    refused = stale.rename(edited)
    assert (refused.status_code, refused.get_json()["code"]) == (409, "scorecard_conflict_revision_changed")

    stale = project["page"]()
    assert page.reload().select(first).status_code == 200
    refused = stale.rename(second)
    assert (refused.status_code, refused.get_json()["code"]) == (409, "scorecard_conflict_selected_changed")

    stale = project["page"]()
    assert page.reload().delete(second).status_code == 200
    refused = stale.rename(second)
    assert (refused.status_code, refused.get_json()["code"]) == (409, "scorecard_conflict_snapshot_missing")
    assert "New name" not in {card["name"] for card in page.reload().cards.values()}


def test_a_what_if_rename_changes_only_its_label(project, client, auth_headers):
    created = client.post(f"{URL}/scenarios", headers=auth_headers, json={"label": "Version 1", "deltas": {}})
    assert created.status_code in (200, 201), created.get_json()
    what_if = created.get_json()["scenario_id"]
    project["adopt"](what_if)
    page = project["page"]()
    before = page.cards[what_if]
    assert page.rename(what_if, "Cheaper build").status_code == 200
    card = page.reload().cards[what_if]
    assert card["label"] == "Cheaper build"
    changed = {key for key in {*card, *before} if card.get(key) != before.get(key)}
    assert changed == {"label"}
