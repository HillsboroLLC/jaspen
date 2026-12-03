from app import server_data_context as context


def _verified_settings(connector_id):
    settings = {
        "verification_results": {"data_context": {"status": "success"}},
    }
    if connector_id == "smartsheet_sync":
        settings.update({
            "smartsheet_data_enabled": True,
            "smartsheet_base_url": "https://api.smartsheet.test",
            "smartsheet_api_token": "token",
            "smartsheet_sheet_id": "sheet-1",
        })
    if connector_id == "snowflake_insights":
        settings["snowflake_table_allowlist"] = ["analytics.allowed", "secret.other"]
    return settings


def test_server_context_fails_closed_without_authorized_project(app, monkeypatch):
    calls = []
    monkeypatch.setattr(context, "get_connector_settings", lambda *args: calls.append(args))

    with app.app_context():
        assert context.build_server_data_context_prompt(
            "user-1", ["salesforce_insights"], authorized_project_id=None,
        ) == ""

    assert calls == []


def test_salesforce_context_is_attached_only_by_id_and_force_reads_with_caps(app, monkeypatch):
    from app import salesforce_sync

    reads = []
    recorded = []
    monkeypatch.setattr(context, "get_connector_settings", lambda *_: _verified_settings("salesforce_insights"))

    def fetch(user_id, **kwargs):
        reads.append((user_id, kwargs))
        return {
            "summary": {"opportunity_count": 30},
            "records": [{"Id": index, "Name": f"Opportunity {index}"} for index in range(30)],
        }

    monkeypatch.setattr(salesforce_sync, "fetch_pipeline_summary", fetch)
    monkeypatch.setattr(
        context, "record_connector_read_result",
        lambda *args, **kwargs: recorded.append((args, kwargs)),
    )

    with app.app_context():
        prompt = context.build_server_data_context_prompt(
            "user-1", ["salesforce_insights"], authorized_project_id="thread-1",
        )

    assert reads == [("user-1", {
        "lookback_days": 90,
        "max_records": context.SALESFORCE_ROW_CAP,
        "force": True,
    })]
    assert "VERIFIED SERVER DATA: salesforce_insights" in prompt
    assert "Opportunity 24" in prompt
    assert "Opportunity 25" not in prompt
    assert recorded[0][0][:3] == ("user-1", "salesforce_insights", "data_context")
    assert recorded[0][1]["succeeded"] is True


def test_snowflake_context_uses_only_allowlisted_table_and_forces_read(app, monkeypatch):
    from app import snowflake_insights

    reads = []
    monkeypatch.setattr(context, "get_connector_settings", lambda *_: _verified_settings("snowflake_insights"))
    monkeypatch.setattr(context, "record_connector_read_result", lambda *args, **kwargs: None)

    def query(user_id, table, **kwargs):
        reads.append((user_id, table, kwargs))
        return {
            "summary": {"table": table, "returned_rows": 60},
            "rows": [{"ROW": index} for index in range(60)],
        }

    monkeypatch.setattr(snowflake_insights, "run_allowlisted_query", query)

    with app.app_context():
        prompt = context.build_server_data_context_prompt(
            "user-1", ["snowflake_insights"], authorized_project_id="thread-1",
        )

    assert reads == [("user-1", "analytics.allowed", {
        "limit": context.SNOWFLAKE_ROW_CAP,
        "force": True,
    })]
    assert '"ROW":49' in prompt
    assert '"ROW":50' not in prompt
    assert "secret.other" not in prompt


def test_smartsheet_context_is_read_only_capped_and_b5_owned(app, monkeypatch):
    from app.connectors import smartsheet

    reads = []
    recorded = []
    monkeypatch.setattr(context, "get_connector_settings", lambda *_: _verified_settings("smartsheet_sync"))

    def get_sheet(config, sheet_id):
        reads.append((config, sheet_id))
        return {
            "id": sheet_id,
            "name": "Pilot",
            "columns": [
                {"id": index, "title": f"Column {index}"}
                for index in range(context.SMARTSHEET_COLUMN_CAP + 2)
            ],
            "rows": [{
                "id": row,
                "cells": [
                    {"columnId": column, "value": f"r{row}c{column}"}
                    for column in range(context.SMARTSHEET_COLUMN_CAP + 2)
                ],
            } for row in range(context.SMARTSHEET_ROW_CAP + 2)],
        }

    monkeypatch.setattr(smartsheet, "smartsheet_get_sheet", get_sheet)
    monkeypatch.setattr(
        context, "record_connector_read_result",
        lambda *args, **kwargs: recorded.append((args, kwargs)),
    )

    with app.app_context():
        prompt = context.build_server_data_context_prompt(
            "user-1", ["smartsheet_sync"], authorized_project_id="thread-1",
        )

    assert reads[0][1] == "sheet-1"
    assert '"row_id":99' in prompt
    assert '"row_id":100' not in prompt
    assert "Column 19" in prompt
    assert "Column 20" not in prompt
    assert recorded[0][1]["read_result"]["name"] == "Pilot"


def test_unverified_or_failed_source_never_reaches_prompt(app, monkeypatch):
    from app import salesforce_sync

    recorded = []
    settings = _verified_settings("salesforce_insights")
    settings["verification_results"]["data_context"]["status"] = "failed"
    monkeypatch.setattr(context, "get_connector_settings", lambda *_: settings)
    monkeypatch.setattr(
        salesforce_sync, "fetch_pipeline_summary",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("unverified source was read")),
    )
    monkeypatch.setattr(
        context, "record_connector_read_result",
        lambda *args, **kwargs: recorded.append((args, kwargs)),
    )
    with app.app_context():
        assert context.build_server_data_context_prompt(
            "user-1", ["salesforce_insights"], authorized_project_id="thread-1",
        ) == ""
    assert recorded == []

    settings["verification_results"]["data_context"]["status"] = "success"
    monkeypatch.setattr(
        salesforce_sync, "fetch_pipeline_summary",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("provider secret detail")),
    )
    with app.app_context():
        assert context.build_server_data_context_prompt(
            "user-1", ["salesforce_insights"], authorized_project_id="thread-1",
        ) == ""
    assert recorded[-1][1] == {
        "succeeded": False,
        "error_message": "RuntimeError",
    }
