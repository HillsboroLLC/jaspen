from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required

from app import db
from app.connector_store import (
    append_sync_audit_event,
    encrypt_token,
    get_connector_settings,
    record_connector_read_result,
    update_connector_settings,
)
from app.models import User
from app.models_pm_sync import PmSyncBinding, PmSyncLink
from app.pm_sync.jira_adapter import create_project, list_projects, test_connection
from app.pm_sync.provider import get_provider
from app.pm_sync.reconciliation import list_logs, reconcile_binding
from app.pm_sync.service import (
    MODES, POLICIES, STATUSES, create_binding, get_plan, preview, push_binding,
    recreate_missing_links, unlink_binding,
)
from app.pm_sync.access import BindingPaused
from app.project_scope import authorized_thread_scope
from app.session_access import SessionAccessError

pm_sync_bp = Blueprint("pm_sync", __name__)


def _user():
    return User.query.get(get_jwt_identity())


def _owned(binding_id, user_id):
    return PmSyncBinding.query.filter_by(id=binding_id, user_id=user_id).first()


def _error(exc, status=400):
    return jsonify({"error": str(exc), "code": "PM_SYNC_ERROR"}), status


def _paused(binding, exc):
    """One answer for a binding that may not sync now. The interface shows the
    approved sentence for ``pause_reason``; the reason code is never the text."""
    db.session.rollback()
    db.session.refresh(binding)
    label = "Smartsheet" if binding.connector_id == "smartsheet_sync" else "Jira"
    return jsonify({
        "error": f"This {label} sync is paused.",
        "code": "PM_SYNC_PAUSED",
        "pause_reason": exc.reason,
        "binding": binding.to_dict(),
    }), 409


def _jira_auth_failure(value):
    text = str(value or "")
    return "HTTP 401" in text or "HTTP 403" in text


def _jira_connection(user_id):
    settings = get_connector_settings(user_id, "jira_sync")
    return {
        "base_url": str(settings.get("jira_base_url") or "").strip(),
        "email": str(settings.get("jira_email") or "").strip(),
        "has_api_token": bool(settings.get("jira_api_token")),
    }


def _smartsheet_connection(user_id):
    settings = get_connector_settings(user_id, "smartsheet_sync")
    return {
        "base_url": str(settings.get("smartsheet_base_url") or "").strip(),
        "sheet_id": str(settings.get("smartsheet_sheet_id") or "").strip(),
        "has_api_token": bool(settings.get("smartsheet_api_token")),
    }


def _reconnect_response(user, binding=None):
    if binding is not None:
        from app.pm_sync.access import mark_binding
        mark_binding(binding, status="reconnect_required", warning_code="authorization_expired")
        db.session.commit()
    connector_id = binding.connector_id if binding is not None else "jira_sync"
    label = "Smartsheet" if connector_id == "smartsheet_sync" else "Jira"
    connection = (
        _smartsheet_connection(user.id)
        if connector_id == "smartsheet_sync"
        else _jira_connection(user.id)
    )
    error = (
        "Your saved Smartsheet connection no longer works. Reconnect it to continue."
        if connector_id == "smartsheet_sync"
        else "Your saved Jira connection no longer works. Enter a new API token to continue."
    )
    return jsonify({
        "error": error,
        "code": f"{label.upper()}_RECONNECT_REQUIRED",
        "connection": connection,
        "binding": binding.to_dict() if binding is not None else None,
    }), 401


def _result_has_auth_failure(result):
    errors = result.get("errors") if isinstance(result, dict) and isinstance(result.get("errors"), list) else []
    return any(_jira_auth_failure(item.get("error") if isinstance(item, dict) else item) for item in errors)


@pm_sync_bp.route("/jira/projects", methods=["GET"])
@jwt_required()
def jira_projects():
    user = _user()
    if not user:
        return _error("User not found", 404)
    try:
        return jsonify({"projects": list_projects(user.id), "connection": _jira_connection(user.id)})
    except Exception as exc:
        if _jira_auth_failure(exc):
            return _reconnect_response(user)
        return jsonify({
            "error": "Jira projects could not be loaded. Check your Jira connection and try again.",
            "code": "JIRA_PROJECTS_UNAVAILABLE",
            "connection": _jira_connection(user.id),
        }), 502


@pm_sync_bp.route("/smartsheet/sheets", methods=["GET"])
@jwt_required()
def smartsheet_sheets():
    user = _user()
    if not user:
        return _error("User not found", 404)
    try:
        return jsonify({
            "sheets": get_provider("smartsheet_sync").list_containers(user.id),
            "connection": _smartsheet_connection(user.id),
        })
    except Exception as exc:
        if _jira_auth_failure(exc):
            return jsonify({
                "error": "Your saved Smartsheet connection no longer works. Reconnect it to continue.",
                "code": "SMARTSHEET_RECONNECT_REQUIRED",
                "connection": _smartsheet_connection(user.id),
            }), 401
        return jsonify({
            "error": "Smartsheet sheets could not be loaded. Check your Smartsheet connection and try again.",
            "code": "SMARTSHEET_SHEETS_UNAVAILABLE",
            "connection": _smartsheet_connection(user.id),
        }), 502


@pm_sync_bp.route("/jira/test-connection", methods=["POST"])
@jwt_required()
def jira_test_connection():
    """Probe transient credentials. Nothing is persisted by this endpoint."""
    try:
        return jsonify(test_connection(request.get_json(silent=True) or {}))
    except Exception as exc:
        if _jira_auth_failure(exc):
            return jsonify({"error": "Jira rejected those credentials. Check the email and enter a new API token.", "code": "JIRA_AUTH_FAILED"}), 401
        return jsonify({"error": "Could not connect to Jira. Check the site URL, email, and API token.", "code": "JIRA_CONNECTION_FAILED"}), 400


@pm_sync_bp.route("/jira/connect", methods=["POST"])
@jwt_required()
def jira_connect():
    user = _user()
    if not user:
        return _error("User not found", 404)
    payload = request.get_json(silent=True) or {}
    try:
        probe = test_connection(payload)
        token = str(payload.get("jira_api_token") or "").strip()
        if token and not encrypt_token(token).startswith("enc::"):
            raise ValueError("Connector credential encryption is not configured. Set CONNECTOR_ENCRYPTION_KEY before saving Jira credentials.")
        saved = update_connector_settings(user.id, "jira_sync", {
            "jira_base_url": str(payload.get("jira_base_url") or "").strip(),
            "jira_email": str(payload.get("jira_email") or "").strip(),
            "jira_api_token": token,
            "connection_status": "connected", "lifecycle_status": "connected",
        })
        from app.pm_sync.access import resume_personal_bindings
        resume_personal_bindings(user.id, "jira_sync")
        db.session.commit()
        append_sync_audit_event(
            user.id, "jira_sync", action="config_update", status="success",
            message="Jira connection saved", metadata={"connected": True},
        )
        return jsonify({
            "success": True, "base_url": probe["base_url"],
            "email": str(payload.get("jira_email") or "").strip(),
            "has_api_token": bool(saved.get("jira_api_token")),
        })
    except Exception as exc:
        if _jira_auth_failure(exc):
            return jsonify({"error": "Jira rejected those credentials. Nothing was saved. Enter a new API token.", "code": "JIRA_AUTH_FAILED"}), 401
        if "CONNECTOR_ENCRYPTION_KEY" in str(exc):
            return _error(exc)
        return jsonify({"error": "Could not connect to Jira. Nothing was saved. Check the site URL, email, and API token.", "code": "JIRA_CONNECTION_FAILED"}), 400


@pm_sync_bp.route("/jira/projects", methods=["POST"])
@jwt_required()
def jira_create_project():
    user = _user()
    if not user:
        return _error("User not found", 404)
    try:
        return jsonify({"project": create_project(user.id, request.get_json(silent=True) or {})}), 201
    except Exception as exc:
        if _jira_auth_failure(exc):
            return _reconnect_response(user)
        return _error(exc)


@pm_sync_bp.route("/preview", methods=["GET"])
@jwt_required()
def binding_preview():
    user = _user()
    if not user:
        return _error("User not found", 404)
    try:
        thread_id = str(request.args.get("thread_id") or "").strip()
        plan_key = str(request.args.get("plan_key") or "").strip()
        group = str(request.args.get("group_under_epics") or "true").lower() not in {"0", "false", "no"}
        authorized_thread_scope(user.id, thread_id)
        plan, resolved = get_plan(user.id, thread_id, plan_key)
        return jsonify({"thread_id": thread_id, "plan_key": resolved, "preview": preview(plan, group)})
    except SessionAccessError:
        raise
    except LookupError as exc:
        return _error(exc, 404)
    except Exception as exc:
        return _error(exc)


@pm_sync_bp.route("/bindings", methods=["POST"])
@jwt_required()
def create_and_send_binding():
    user = _user()
    if not user:
        return _error("User not found", 404)
    try:
        binding, plan = create_binding(user, request.get_json(silent=True) or {})
        result = push_binding(binding, plan, trigger="send")
        if _result_has_auth_failure(result):
            return _reconnect_response(user, binding)
        return jsonify({"binding": binding.to_dict(), "result": result}), 201 if result.get("success") else 207
    except SessionAccessError:
        raise
    except LookupError as exc:
        return _error(exc, 404)
    except Exception as exc:
        db.session.rollback()
        return _error(exc)


@pm_sync_bp.route("/bindings", methods=["GET"])
@jwt_required()
def list_bindings():
    user = _user()
    if not user:
        return _error("User not found", 404)
    query = PmSyncBinding.query.filter_by(user_id=user.id)
    thread_id = str(request.args.get("thread_id") or "").strip()
    plan_key = str(request.args.get("plan_key") or "").strip()
    connector_id = str(request.args.get("connector_id") or "").strip().lower()
    if thread_id:
        query = query.filter_by(thread_id=thread_id)
    if plan_key:
        query = query.filter_by(plan_key=plan_key)
    if connector_id:
        query = query.filter_by(connector_id=connector_id)
    rows = query.order_by(PmSyncBinding.created_at.desc()).all()
    from app.pm_sync.access import binding_owner_pause_reason, mark_binding
    changed = False
    for row in rows:
        reason = binding_owner_pause_reason(row)
        if reason and row.status != "paused":
            mark_binding(row, status="paused", warning_code=reason, pause_reason=reason)
            changed = True
    if changed:
        db.session.commit()
    return jsonify({"bindings": [row.to_dict() for row in rows]})


@pm_sync_bp.route("/bindings/<binding_id>", methods=["GET"])
@jwt_required()
def get_binding(binding_id):
    user = _user()
    binding = _owned(binding_id, user.id) if user else None
    if not binding:
        return _error("Binding not found", 404)
    links = PmSyncLink.query.filter_by(binding_id=binding.id).all()
    return jsonify({"binding": binding.to_dict(), "links": [link.to_dict() for link in links], "logs": list_logs(binding)})


@pm_sync_bp.route("/bindings/<binding_id>", methods=["PATCH"])
@jwt_required()
def update_binding(binding_id):
    user = _user()
    binding = _owned(binding_id, user.id) if user else None
    if not binding:
        return _error("Binding not found", 404)
    from app.pm_sync.access import enforce_binding_owner, resume_binding
    try:
        enforce_binding_owner(binding)
    except BindingPaused as exc:
        return _paused(binding, exc)
    data = request.get_json(silent=True) or {}
    status = str(data.get("status") or "").strip().lower()
    if status and status != "paused" and binding.status == "paused":
        if status != "active":
            # R1: a paused binding leaves "paused" only through the checked
            # resume. No other status may be written over it.
            return _paused(binding, BindingPaused((binding.config or {}).get("pause_reason") or "paused"))
        # Setting a paused binding active is a resume: same checks, and the
        # pause reason is cleared, exactly as POST .../resume.
        try:
            resume_binding(binding, actor_user_id=user.id)
        except BindingPaused as exc:
            return _paused(binding, exc)
        status = ""
    policy = str(data.get("conflict_policy") or "").strip().lower()
    mode = str(data.get("mode") or "").strip().lower()
    if status:
        if status not in STATUSES:
            return _error("Invalid binding status")
        binding.status = status
    if policy:
        if policy not in POLICIES:
            return _error("Invalid conflict policy")
        binding.conflict_policy = policy
        binding.policy_set_by_user_id = user.id
        from datetime import datetime
        binding.policy_set_at = datetime.utcnow()
    if mode:
        if mode not in MODES:
            return _error("Invalid sync mode")
        binding.mode = mode
    if "field_policy_overrides" in data:
        if not isinstance(data["field_policy_overrides"], dict):
            return _error("field_policy_overrides must be an object")
        if any(value not in POLICIES for value in data["field_policy_overrides"].values()):
            return _error("Invalid field conflict policy")
        binding.field_policy_overrides = data["field_policy_overrides"]
    db.session.commit()
    return jsonify({"binding": binding.to_dict()})


@pm_sync_bp.route("/bindings/<binding_id>/sync", methods=["POST"])
@jwt_required()
def sync_binding(binding_id):
    user = _user()
    binding = _owned(binding_id, user.id) if user else None
    if not binding:
        return _error("Binding not found", 404)
    try:
        result = reconcile_binding(binding, trigger="sync_now")
        if _result_has_auth_failure(result):
            return _reconnect_response(user, binding)
        return jsonify({"binding": binding.to_dict(), "result": result, "logs": list_logs(binding)})
    except BindingPaused as exc:
        return _paused(binding, exc)
    except Exception as exc:
        db.session.rollback()
        record_connector_read_result(
            user.id,
            binding.connector_id,
            "plan_sync",
            succeeded=False,
            error_message=str(exc),
        )
        if _jira_auth_failure(exc):
            return _reconnect_response(user, binding)
        return _error(exc, 502)


@pm_sync_bp.route("/bindings/<binding_id>/recreate-missing", methods=["POST"])
@jwt_required()
def recreate_missing_binding_issues(binding_id):
    user = _user()
    binding = _owned(binding_id, user.id) if user else None
    if not binding:
        return _error("Binding not found", 404)
    try:
        result = recreate_missing_links(binding)
        if _result_has_auth_failure(result):
            return _reconnect_response(user, binding)
        return jsonify({"binding": binding.to_dict(), "result": result, "logs": list_logs(binding)})
    except BindingPaused as exc:
        return _paused(binding, exc)
    except Exception as exc:
        db.session.rollback()
        if _jira_auth_failure(exc):
            return _reconnect_response(user, binding)
        return _error(exc, 502)


@pm_sync_bp.route("/bindings/<binding_id>/resume", methods=["POST"])
@jwt_required()
def resume_plan_binding(binding_id):
    """Explicitly resume a paused binding. Only its owner, and only once the
    reason it paused no longer applies (current editing role, membership)."""
    from app.pm_sync.access import resume_binding

    user = _user()
    binding = _owned(binding_id, user.id) if user else None
    if not binding:
        return _error("Binding not found", 404)
    try:
        resume_binding(binding, actor_user_id=user.id)
    except BindingPaused as exc:
        return _paused(binding, exc)
    return jsonify({"binding": binding.to_dict(), "logs": list_logs(binding)})


@pm_sync_bp.route("/bindings/<binding_id>/unlink", methods=["POST"])
@jwt_required()
def unlink_plan_binding(binding_id):
    user = _user()
    binding = _owned(binding_id, user.id) if user else None
    if not binding:
        return _error("Binding not found", 404)
    try:
        unlink_binding(binding)
        return jsonify({"binding": binding.to_dict(), "logs": list_logs(binding)})
    except BindingPaused as exc:
        return _paused(binding, exc)
    except Exception as exc:
        db.session.rollback()
        return _error(exc)
