from unittest.mock import patch

import pytest

from app import db
from app.models_pm_sync import PmSyncBinding, PmSyncLink
from app.pm_sync.reconciliation import reconcile_binding
from app.pm_sync.service import push_binding


PLAN = {
    "scorecard_id": "score-1",
    "name": "Pilot plan",
    "tasks": [{
        "id": "task-1",
        "title": "Validate pilot",
        "status": "todo",
        "owner": "Human Owner",
        "owner_email": "owner@example.test",
        "due_date": "2026-12-01",
        "depends_on": [],
        "updated_at": "2026-11-20T10:00:00",
    }],
}


def _binding(user, mode="two_way"):
    binding = PmSyncBinding(
        user_id=user.id,
        thread_id="thread-1",
        plan_key="score-1",
        connector_id="smartsheet_sync",
        external_container_id="sheet-1",
        external_container_url="https://app.smartsheet.test/sheets/sheet-1",
        mode=mode,
        conflict_policy="latest_wins",
        policy_set_by_user_id=user.id,
        field_policy_overrides={},
        config={
            "group_under_epics": False,
            "human_owned_fields": ["owner", "owner_email"],
        },
        user_map={},
    )
    db.session.add(binding)
    db.session.commit()
    return binding


class _Provider:
    supports_phases = False
    supports_parenting = False
    supports_dependencies = False

    def __init__(self):
        self.created = 0
        self.updates = []

    def assert_connected(self, user_id, container_id=None):
        assert container_id == "sheet-1"
        return {"sheet_id": container_id}

    def recover_item(self, config, binding, entity_id):
        return None

    def create_items(self, config, binding, items):
        self.created += len(items)
        return {"items": [{"external_id": f"row-{index + 1}"} for index, _ in enumerate(items)]}

    def update_item(self, config, binding, external_id, changes, task=None):
        self.updates.append((external_id, dict(changes)))
        return {"status_mapped": True}

    def set_identity(self, config, binding, external_id, entity_type, jaspen_id):
        return None

    def ensure_recovery_identity(self, config, binding, external_id, jaspen_id):
        return None

    def find_missing_items(self, config, binding, external_ids):
        return set()

    def get_item(self, config, binding, external_id):
        return {
            "deleted": False,
            "values": {
                "title": "Validate pilot",
                "status": "todo",
                "due_date": "2026-12-01",
                "owner": "Remote Owner Must Not Win",
            },
            "changed_at": {},
            "version": "2026-11-20T10:00:00",
            "supported_fields": ["title", "status", "due_date"],
            "owner_change": {},
            "parent_id": None,
        }


def test_smartsheet_push_is_plan_scoped_idempotent_and_preserves_human_owner(test_user):
    binding = _binding(test_user, mode="push_only")
    provider = _Provider()

    with patch("app.pm_sync.service.get_provider", return_value=provider):
        first = push_binding(binding, PLAN, trigger="send")
        second = push_binding(binding, PLAN, trigger="sync_now")

    assert first["success"] is True
    assert first["created"] == 1
    assert second["created"] == 0
    assert second["updated"] == 1
    assert provider.created == 1
    assert provider.updates == [("row-1", {
        "title": "Validate pilot",
        "status": "todo",
        "due_date": "2026-12-01",
    })]
    link = PmSyncLink.query.filter_by(
        binding_id=binding.id, entity_type="task", jaspen_id="task-1",
    ).one()
    assert link.external_id == "row-1"
    assert link.base_snapshot["_jaspen_owner"] == "Human Owner"
    assert "owner" not in link.base_snapshot["_synced_fields"]


def test_smartsheet_two_way_reconciliation_never_overwrites_human_owned_fields(test_user):
    binding = _binding(test_user)
    provider = _Provider()
    plan = {**PLAN, "tasks": [dict(PLAN["tasks"][0])]}

    with patch("app.pm_sync.service.get_provider", return_value=provider):
        push_binding(binding, plan, trigger="send")

    with patch("app.pm_sync.reconciliation.get_provider", return_value=provider), patch(
        "app.pm_sync.reconciliation.get_plan", return_value=(plan, "score-1"),
    ):
        result = reconcile_binding(binding, trigger="sync_now")

    assert result["success"] is True
    assert plan["tasks"][0]["owner"] == "Human Owner"
    assert plan["tasks"][0]["owner_email"] == "owner@example.test"


def test_legacy_smartsheet_sync_hides_unknown_project(client, auth_headers):
    response = client.post(
        "/api/v1/connectors/threads/thread-1/smartsheet/sync",
        json={},
        headers=auth_headers,
    )
    assert response.status_code == 404
    assert response.get_json()["code"] == "not_found"


def test_smartsheet_adapter_maps_only_non_human_owned_fields(monkeypatch):
    from app.pm_sync import smartsheet_adapter as adapter

    monkeypatch.setattr(adapter, "get_connector_settings", lambda *_: {
        "connection_status": "connected",
        "smartsheet_base_url": "https://api.smartsheet.test",
        "smartsheet_api_token": "token",
        "smartsheet_sheet_id": "sheet-1",
        "smartsheet_field_mapping": {},
    })
    calls = []

    def request(_config, method, path, body=None, params=None):
        calls.append((method, path, body, params))
        if method == "GET":
            return {"data": {
                "id": "sheet-1",
                "name": "Pilot",
                "permalink": "https://app.smartsheet.test/sheets/sheet-1",
                "columns": [
                    {"id": 1, "title": "Task Name"},
                    {"id": 2, "title": "Status"},
                    {"id": 3, "title": "Due Date"},
                    {"id": 4, "title": "Assigned To"},
                    {"id": 5, "title": "Jaspen Metadata"},
                ],
                "rows": [],
            }}
        return {"data": [{"id": "row-1"}]}

    monkeypatch.setattr(adapter, "_request", request)
    provider = adapter.SmartsheetProvider()
    binding = type("Binding", (), {
        "id": "binding-1",
        "thread_id": "thread-1",
        "config": {},
    })()
    config = provider.assert_connected("user-1", "sheet-1")
    created = provider.create_items(config, binding, [{
        "entity_type": "task",
        "jaspen_id": "task-1",
        "task": PLAN["tasks"][0],
    }])

    assert created == {"items": [{"external_id": "row-1"}]}
    post_body = next(body for method, _path, body, _params in calls if method == "POST")
    column_ids = {cell["columnId"] for cell in post_body[0]["cells"]}
    assert column_ids == {1, 2, 3, 5}
    assert 4 not in column_ids


def test_smartsheet_binding_requires_durable_recovery_metadata(monkeypatch):
    from app.pm_sync import smartsheet_adapter as adapter

    monkeypatch.setattr(adapter, "get_connector_settings", lambda *_: {
        "connection_status": "connected",
        "smartsheet_api_token": "token",
        "smartsheet_sheet_id": "sheet-1",
    })
    monkeypatch.setattr(adapter, "_request", lambda *_args, **_kwargs: {
        "data": {
            "id": "sheet-1",
            "columns": [{"id": 1, "title": "Task Name"}],
            "rows": [],
        },
    })

    with pytest.raises(ValueError, match="Jaspen Metadata"):
        adapter.SmartsheetProvider().assert_connected("user-1", "sheet-1")
