"""Release tier selection (scripts/release_tier.py) on synthetic histories.

Each test copies the script into a throwaway repository, so the commits, the
files and the tests it finds are all synthetic.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_tier.py"

AI_AGENT = '''\
from flask import Blueprint

bp = Blueprint("ai_agent", __name__)


def refresh_knowledge_signals(thread):
    extracted = {"signals": []}
    return extracted


def queue_scorecards(options):
    return list(options)


def charge_for_reply(user, amount):
    return amount


def build_wbs_tasks(plan):
    return plan


def unrelated_helper(value):
    return value
'''


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "scripts" / "release_tier.py")
    routes = repo / "backend" / "app" / "routes"
    routes.mkdir(parents=True)
    (routes / "ai_agent.py").write_text(AI_AGENT)
    tests = repo / "backend" / "tests" / "journeys"
    tests.mkdir(parents=True)
    (repo / "backend" / "tests" / "test_knowledge_confidence_and_title.py").write_text(
        "def test_refresh_knowledge_signals():\n    pass\n")
    (tests / "test_insights_decision_workspace.py").write_text("def test_journey():\n    pass\n")
    (repo / "backend" / "tests" / "test_ai_reply_patterns.py").write_text("def test_patterns():\n    pass\n")
    (repo / "backend" / "tests" / "test_unrelated.py").write_text("def test_other():\n    pass\n")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _commit(repo, changes, message="change"):
    for path, edit in changes.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        before = target.read_text() if target.exists() else ""
        target.write_text(edit(before) if callable(edit) else edit)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _classify(repo, base, head):
    result = subprocess.run(
        ["python3", str(repo / "scripts" / "release_tier.py"), "classify", base, head, "--json"],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def _edit_in(function, new_line):
    """Insert a line at the top of ``function``'s body in ai_agent.py."""
    def edit(text):
        header = f"def {function}("
        start = text.index(header)
        body = text.index("\n", start) + 1
        return text[:body] + f"    {new_line}\n" + text[body:]
    return edit


AGENT = "backend/app/routes/ai_agent.py"


def test_change_inside_one_workflow_is_tier_1_with_its_journeys(repo):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {AGENT: _edit_in("refresh_knowledge_signals", "limit = 2000")})
    result = _classify(repo, base, head)
    assert result["tier"] == 1, result["reasons"]
    assert result["areas"] == ["insights"]
    assert "tests/journeys/test_insights_decision_workspace.py" in result["backend_tests"]
    assert "tests/test_knowledge_confidence_and_title.py" in result["backend_tests"]
    assert "tests/test_ai_reply_patterns.py" in result["backend_tests"]
    assert "tests/test_unrelated.py" not in result["backend_tests"]


def test_comments_do_not_escalate_but_billing_code_does(repo):
    base = _git(repo, "rev-parse", "HEAD")
    comment = _commit(repo, {AGENT: _edit_in("refresh_knowledge_signals", "# never charge credits here")})
    assert _classify(repo, base, comment)["tier"] == 1

    billing = _commit(repo, {AGENT: _edit_in("refresh_knowledge_signals", "reserve_credits(thread)")})
    result = _classify(repo, comment, billing)
    assert result["tier"] == 2
    assert any("billing" in reason for reason in result["reasons"])


@pytest.mark.parametrize(
    "line, expected",
    [
        ("db.session.commit()", "persistence"),
        ("stop_reason = 'max_tokens'", "shared AI orchestration"),
        ("check = require_write_access(thread)", "permissions or tenant isolation"),
    ],
)
def test_shared_risk_inside_a_workflow_function_is_tier_2(repo, line, expected):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {AGENT: _edit_in("refresh_knowledge_signals", line)})
    result = _classify(repo, base, head)
    assert result["tier"] == 2
    assert any(expected in reason for reason in result["reasons"]), result["reasons"]


def test_enclosing_function_name_escalates(repo):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {AGENT: _edit_in("charge_for_reply", "amount = round(amount, 2)")})
    result = _classify(repo, base, head)
    assert result["tier"] == 2
    assert any("charge_for_reply" in reason and "billing" in reason for reason in result["reasons"])


def test_two_workflows_are_tier_2(repo):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {
        AGENT: lambda text: _edit_in("build_wbs_tasks", "plan = list(plan)")(
            _edit_in("queue_scorecards", "options = list(options)")(text)),
    })
    result = _classify(repo, base, head)
    assert result["tier"] == 2
    assert any("more than one workflow" in reason for reason in result["reasons"])


def test_undetermined_workflow_is_tier_2(repo):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {AGENT: _edit_in("unrelated_helper", "value = str(value)")})
    result = _classify(repo, base, head)
    assert result["tier"] == 2
    assert any("workflow cannot be determined" in reason for reason in result["reasons"])


@pytest.mark.parametrize(
    "path, expected",
    [
        ("backend/migrations/versions/abc_add_column.py", "database migration"),
        ("backend/app/models.py", "data model"),
        ("backend/app/billing_phase12.py", "billing"),
        ("backend/app/ai_providers/anthropic.py", "provider adapter"),
        ("backend/app/org_access.py", "tenant isolation"),
        ("backend/app/scorecards.py", "persistence"),
        ("backend/requirements.txt", "dependencies"),
        ("deploy/staging/stage-release.sh", "release tooling"),
        (".github/workflows/ci.yml", "release tooling"),
        ("scripts/release_tier.py", "release tooling"),
        ("backend/tests/conftest.py", "shared test setup"),
        ("backend/app/something_new.py", "workflow cannot be determined"),
        ("Makefile", "not covered by the tier rules"),
    ],
)
def test_cross_cutting_paths_are_tier_2(repo, path, expected):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {path: lambda text: text + "# change\n"})
    result = _classify(repo, base, head)
    assert result["tier"] == 2
    assert any(expected in reason for reason in result["reasons"]), result["reasons"]


def test_workflow_module_frontend_and_docs_changes_stay_tier_1(repo):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {
        "backend/app/knowledge_signals.py": "def merge_signals():\n    return []\n",
        "frontend/src/components/InsightsPanel.jsx": "export default function InsightsPanel() { return null; }\n",
        "docs/notes.md": "notes\n",
    })
    result = _classify(repo, base, head)
    assert result["tier"] == 1, result["reasons"]
    assert result["areas"] == ["docs", "frontend", "insights"]
    assert result["frontend_files"] == ["frontend/src/components/InsightsPanel.jsx"]


def test_empty_diff_is_tier_2(repo):
    head = _git(repo, "rev-parse", "HEAD")
    result = _classify(repo, head, head)
    assert result["tier"] == 2
    assert "risk cannot be determined" in result["reasons"][0]


def test_run_refuses_a_head_that_is_not_checked_out(repo, tmp_path):
    base = _git(repo, "rev-parse", "HEAD")
    head = _commit(repo, {AGENT: _edit_in("refresh_knowledge_signals", "limit = 2000")})
    _git(repo, "checkout", "-q", base)
    result = subprocess.run(
        ["python3", str(repo / "scripts" / "release_tier.py"), "run", base, head,
         "--evidence-out", str(tmp_path / "evidence.txt")],
        check=False, capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert not (tmp_path / "evidence.txt").exists()
