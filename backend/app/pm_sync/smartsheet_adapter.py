"""Smartsheet provider for the per-plan ``pm_sync`` contract."""

from __future__ import annotations

from app.connector_store import get_connector_settings
from app.connectors.smartsheet import DEFAULT_MAPPING, _request
from app.pm_sync.provider import ProjectToolProvider


def _text(value):
    return str(value or "").strip()


def _payload(response):
    value = response.get("data") if isinstance(response, dict) else None
    return value if isinstance(value, dict) else {}


def _runtime_config(user_id, sheet_id=None, *, require_sheet=True):
    settings = get_connector_settings(user_id, "smartsheet_sync")
    if str(settings.get("connection_status") or "").lower() != "connected":
        raise ValueError("Smartsheet is not connected for this account.")
    target = _text(sheet_id or settings.get("smartsheet_sheet_id") or settings.get("external_workspace"))
    config = {
        "base_url": settings.get("smartsheet_base_url"),
        "access_token": settings.get("smartsheet_api_token"),
        "sheet_id": target,
        "field_mapping": settings.get("smartsheet_field_mapping")
        if isinstance(settings.get("smartsheet_field_mapping"), dict) else {},
    }
    required = ("access_token", "sheet_id") if require_sheet else ("access_token",)
    missing = [key for key in required if not config.get(key)]
    if missing:
        raise ValueError("Smartsheet configuration is missing: " + ", ".join(missing))
    return config


def _mapping(config, binding):
    mapping = dict(DEFAULT_MAPPING)
    for source in (config.get("field_mapping"), (binding.config or {}).get("field_mapping")):
        if not isinstance(source, dict):
            continue
        for field, title in source.items():
            if field in mapping and _text(title):
                mapping[field] = _text(title)
    return mapping


def _sheet(config):
    return _payload(_request(config, "GET", f"2.0/sheets/{config['sheet_id']}"))


def _columns(sheet):
    return {
        _text(column.get("title")): column.get("id")
        for column in (sheet.get("columns") or [])
        if isinstance(column, dict) and _text(column.get("title")) and column.get("id") is not None
    }


def _require_recovery_column(sheet):
    if "Jaspen Metadata" not in _columns(sheet):
        raise ValueError("The selected Smartsheet sheet is missing its Jaspen Metadata column.")


def _cell_values(row, sheet):
    titles = {
        str(column.get("id")): _text(column.get("title"))
        for column in (sheet.get("columns") or []) if isinstance(column, dict)
    }
    values = {}
    for cell in row.get("cells") or []:
        if not isinstance(cell, dict):
            continue
        title = titles.get(str(cell.get("columnId"))) or _text(cell.get("columnName"))
        if not title:
            continue
        value = cell.get("displayValue")
        if value is None:
            value = cell.get("value")
        values[title] = value
    return values


def _status(value):
    normalized = _text(value).lower().replace("-", "_").replace(" ", "_")
    mapping = {
        "not_started": "todo",
        "to_do": "todo",
        "todo": "todo",
        "in_progress": "in_progress",
        "blocked": "blocked",
        "complete": "done",
        "completed": "done",
        "done": "done",
    }
    return mapping.get(normalized), None if normalized in mapping else (_text(value) or None)


def _metadata(binding, entity_type, jaspen_id):
    return f"binding={binding.id};entity={entity_type};jaspen={jaspen_id}"


def _cells(task, binding, config, column_map, *, entity_type="task", jaspen_id=None):
    mapping = _mapping(config, binding)
    values = {
        "title": _text(task.get("title")) or "Untitled task",
        # Owner is deliberately human-owned in Jaspen and is not synchronized.
        "status": _text(task.get("status")) or "todo",
        "due_date": _text(task.get("due_date")),
    }
    cells = []
    for field in ("title", "status", "due_date"):
        column_id = column_map.get(mapping[field])
        if column_id is not None:
            cells.append({"columnId": column_id, "value": values[field]})
    metadata_id = column_map.get("Jaspen Metadata")
    if metadata_id is not None:
        cells.append({
            "columnId": metadata_id,
            "value": _metadata(binding, entity_type, jaspen_id or task.get("id")),
        })
    return cells


def _rows_from_response(response):
    data = response.get("data") if isinstance(response, dict) else None
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        rows = data.get("result") or data.get("data")
        if isinstance(rows, list):
            return rows
        return [data]
    return []


class SmartsheetProvider(ProjectToolProvider):
    connector_id = "smartsheet_sync"
    supports_phases = False
    supports_dependencies = False
    supports_parenting = False

    def assert_connected(self, user_id, container_id=None):
        config = _runtime_config(user_id, container_id)
        # This is an authenticated read of the binding's exact destination.
        sheet = _sheet(config)
        _require_recovery_column(sheet)
        config["sheet_name"] = _text(sheet.get("name"))
        config["permalink"] = _text(sheet.get("permalink"))
        return config

    def list_containers(self, user_id):
        config = _runtime_config(user_id, require_sheet=False)
        response = _payload(_request(config, "GET", "2.0/sheets", params={"includeAll": "true", "pageSize": 100}))
        return [
            {
                "id": _text(item.get("id")),
                "key": _text(item.get("id")),
                "name": _text(item.get("name")),
                "url": _text(item.get("permalink")),
            }
            for item in (response.get("data") or []) if isinstance(item, dict) and item.get("id")
        ]

    def create_container(self, user_id, payload):
        raise ValueError("Create the Smartsheet sheet in Smartsheet, then choose it here.")

    def recover_item(self, config, binding, entity_id):
        needle = _metadata(binding, "task", entity_id)
        sheet = _sheet(config)
        for row in sheet.get("rows") or []:
            if not isinstance(row, dict):
                continue
            if needle in {_text(value) for value in _cell_values(row, sheet).values()}:
                return {"id": _text(row.get("id"))}
        return None

    def set_identity(self, config, binding, external_id, entity_type, jaspen_id):
        sheet = _sheet(config)
        metadata_id = _columns(sheet).get("Jaspen Metadata")
        if metadata_id is None:
            return None
        _request(config, "PUT", f"2.0/sheets/{config['sheet_id']}/rows", body=[{
            "id": int(external_id) if str(external_id).isdigit() else external_id,
            "cells": [{"columnId": metadata_id, "value": _metadata(binding, entity_type, jaspen_id)}],
        }])
        return None

    def ensure_recovery_identity(self, config, binding, external_id, jaspen_id):
        return self.set_identity(config, binding, external_id, "task", jaspen_id)

    def find_missing_items(self, config, binding, external_ids):
        missing = set()
        for external_id in external_ids:
            try:
                if self.get_item(config, binding, external_id).get("deleted"):
                    missing.add(str(external_id))
            except Exception as exc:
                if "404" in str(exc):
                    missing.add(str(external_id))
                else:
                    raise
        return missing

    def create_items(self, config, binding, items):
        sheet = _sheet(config)
        column_map = _columns(sheet)
        rows = [{
            "toBottom": True,
            "cells": _cells(
                item.get("task") or {}, binding, config, column_map,
                entity_type=item.get("entity_type") or "task",
                jaspen_id=item.get("jaspen_id"),
            ),
        } for item in items]
        response = _request(config, "POST", f"2.0/sheets/{config['sheet_id']}/rows", body=rows)
        created = _rows_from_response(response)
        return {"items": [
            {"external_id": _text(row.get("id") or row.get("rowId"))}
            for row in created if isinstance(row, dict)
        ]}

    def update_item(self, config, binding, external_id, changes, task=None):
        merged = dict(task or {})
        merged.update(changes or {})
        sheet = _sheet(config)
        cells = _cells(merged, binding, config, _columns(sheet), jaspen_id=merged.get("id"))
        _request(config, "PUT", f"2.0/sheets/{config['sheet_id']}/rows", body=[{
            "id": int(external_id) if str(external_id).isdigit() else external_id,
            "cells": cells,
        }])
        return {"status_mapped": True}

    def create_dependency(self, config, binding, prerequisite_id, dependent_id):
        return ""

    def get_item(self, config, binding, external_id):
        try:
            response = _request(
                config,
                "GET",
                f"2.0/sheets/{config['sheet_id']}/rows/{external_id}",
            )
        except Exception as exc:
            if "404" in str(exc):
                return {"deleted": True, "values": {}, "changed_at": {}, "version": None}
            raise
        row = _payload(response)
        sheet = _sheet(config)
        values = _cell_values(row, sheet)
        mapping = _mapping(config, binding)
        status, status_error = _status(values.get(mapping["status"]))
        modified = _text(row.get("modifiedAt")) or None
        canonical = {
            "title": values.get(mapping["title"]) or "",
            "status": status,
            "due_date": values.get(mapping["due_date"]) or None,
        }
        return {
            "deleted": False,
            "values": canonical,
            "changed_at": {key: modified for key in canonical if modified},
            "version": modified,
            "status_error": status_error,
            "created_at": _text(row.get("createdAt")) or None,
            "owner_change": {},
            "parent_id": None,
            "supported_fields": ["title", "status", "due_date"],
            "url": config.get("permalink") or "",
        }
