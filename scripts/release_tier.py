#!/usr/bin/env python3
"""Risk tier and focused checks for a Jaspen change (staging release workflow).

    release_tier.py classify <base> <head> [--json]
    release_tier.py run <base> <head> --evidence-out FILE [--tier 2]

Tier 2 (full suites before a staging deploy) is chosen for billing, security,
tenant isolation, migrations, persistence, shared AI orchestration, provider
adapters, response validation, release tooling and dependencies; for a change
that touches more than one workflow; and whenever the risk cannot be
determined. Everything else is Tier 1: the focused backend tests, the affected
customer-journey tests, the related frontend tests and build, and the secret
scan, with full regression running afterwards in GitHub CI.

``run`` performs the checks for the tier and writes the evidence file that
deploy/staging/stage-release.sh verifies (G0). It never lowers a tier; ``--tier
2`` raises one. Uses only git, pytest, jest (react-scripts) and the existing
secret scanner.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND = REPO_ROOT / "backend"
FRONTEND = REPO_ROOT / "frontend"

# Cross-cutting paths: any change here is Tier 2.
TIER2_PATHS = (
    (r"^backend/migrations/", "database migration"),
    (r"^backend/migrate_production\.py$", "database migration"),
    (r"^backend/app/models[^/]*\.py$|^backend/app/models/", "data model"),
    (r"^backend/app/billing[^/]*\.py$|^backend/app/routes/billing\.py$", "billing"),
    (r"credit|stripe|entitlement|founder_entitlements|rate_limits", "billing or request limits"),
    (r"^backend/app/ai_runtime\.py$|^backend/app/ai_providers/|^backend/app/ai_governance\.py$"
     r"|^backend/app/ai_context\.py$|^backend/app/context_budget\.py$|^backend/app/prompt_version\.py$"
     r"|^backend/app/conversation_turn\.py$|^backend/app/tool_registry\.py$",
     "shared AI orchestration, provider adapter or response handling"),
    (r"^backend/app/routes/auth\.py$|^backend/app/(access_controls|session_access|org_access|organization_scope"
     r"|orgs|project_scope|share_ownership|sharing|sso_provider|safe_redirect|secure_logging"
     r"|public_intake_controls)\.py$",
     "security, permissions or tenant isolation"),
    (r"^backend/app/routes/sessions\.py$|^backend/app/(scorecards|scenarios_store|project_changes"
     r"|decision_records|decision_ledger)\.py$", "persistence"),
    (r"^backend/app/__init__\.py$|^backend/app/config[^/]*\.py$|^backend/wsgi\.py$", "application setup"),
    (r"^backend/requirements[^/]*\.txt$|^frontend/package(-lock)?\.json$|^frontend/\.nvmrc$", "dependencies"),
    (r"^deploy/|^\.github/|^scripts/release_tier\.py$|^scripts/scan_secrets\.py$", "release tooling or CI"),
    (r"^backend/tests/conftest\.py$|^backend/tests/journeys/conftest\.py$|^backend/pytest\.ini$",
     "shared test setup"),
)

# Very large shared modules: classified by what the changed lines touch.
SHARED_MODULES = ("backend/app/routes/ai_agent.py", "backend/app/routes/strategy.py")
ESCALATING_SYMBOLS = (
    (r"credit|billing|charge|reserv|settle|stripe|entitle|plan_key|is_tool_allowed|_limits?\b|limiter",
     "billing, entitlements or request limits"),
    (r"permission|authoriz|require_write|organization|tenant|org_id|jwt|share_token|_authorized_",
     "permissions or tenant isolation"),
    (r"save_project_session|save_user_sessions|save_one_project|run_project_write|upsert_scorecard"
     r"|apply_scorecard_edit_in_place|db\.session|\.commit\(|base_revision",
     "persistence"),
    (r"_anthropic_message_create|_generate_routed|_generate_assistant_reply|_stream_assistant_reply"
     r"|_anthropic_tool_definitions|_PROMPT_SEGMENTS|MAX_MUTATIONS|_mutation_guard|_execute_local_tool"
     r"|stop_reason|TruncatedToolCall|_tool_error|_tool_success",
     "shared AI orchestration or tool handling"),
)

# Workflow areas, by file and (inside shared modules) by changed function name.
FILE_AREAS = (
    (r"knowledge_signals|routes/insights|intake_readiness|conversation_title", "insights"),
    (r"decision_state|decision_fingerprint|decision_metrics|decision_kits/|batch|rubric", "scoring"),
    (r"decision_selection|decision_capture|decision_recommendation|plan_jobs|legacy_plan", "execution"),
    (r"decision_report|decision_narrative|routes/reports|routes/export|decision_asset_email", "reports"),
    (r"connector|jira|smartsheet|salesforce|snowflake|netsuite|oracle|servicenow|pm_sync|server_data_context",
     "connectors"),
)
FUNCTION_AREAS = (
    (r"knowledge|insight|readiness|title", "insights"),
    (r"score|scoring|rubric|queue|scorecard|option_attr|fact|tradeoff|evidence", "scoring"),
    (r"wbs|plan_build|execution|record_decision|decision_record", "execution"),
    (r"report|one_pager|export|share", "reports"),
    (r"connector|jira|smartsheet", "connectors"),
)
# Realistic customer-journey coverage per workflow. A Tier 1 change must reach one.
JOURNEYS = {
    "insights": ["tests/test_knowledge_confidence_and_title.py", "tests/journeys/test_insights_decision_workspace.py"],
    "scoring": ["tests/journeys/test_rubric_direct_actions.py", "tests/journeys/test_free_session_blockers.py"],
    "execution": ["tests/journeys/test_b1_plan_interleavings.py", "tests/test_decision_flow_stabilization.py"],
    "reports": ["tests/test_decision_report_exports.py"],
    "connectors": ["tests/test_connectors.py"],
    "frontend": [],
    "docs": [],
}
DOC_ONLY = re.compile(r"\.(md|txt|docx|xlsx|pdf)$|^docs/")


def git(*args):
    return subprocess.run(["git", "-C", str(REPO_ROOT), *args], check=True, capture_output=True,
                          text=True).stdout


def changed_files(base, head):
    return [line for line in git("diff", "--name-only", f"{base}..{head}").splitlines() if line]


def _enclosing(source_lines, line_number):
    """The top-level function, class or constant that contains a line (1-based) of a Python file."""
    for text in reversed(source_lines[:max(line_number, 1)]):
        match = re.match(r"(?:async\s+)?def\s+(\w+)|class\s+(\w+)|([A-Z_][A-Z0-9_]*)\s*=", text)
        if match:
            return next(group for group in match.groups() if group)
    return ""


def hunks(base, head, path):
    """(enclosing top-level name, changed code lines) per hunk, ignoring whitespace and comments.

    git's own hunk headers guess function names from text and can name a line
    inside a prompt string, so the name comes from the file at the hunk's line.
    """
    try:
        source = git("show", f"{head}:{path}").splitlines()
    except subprocess.CalledProcessError:
        source = []
    out, current = [], None
    for line in git("diff", "-w", "-U0", f"{base}..{head}", "--", path).splitlines():
        if line.startswith("@@"):
            start = int(re.search(r"\+(\d+)", line).group(1))
            current = {"function": _enclosing(source, start), "lines": []}
            out.append(current)
        elif current is not None and line[:1] in "+-" and not line.startswith(("+++", "---")):
            code = line[1:]
            if not code.lstrip().startswith("#"):
                current["lines"].append(code)
    return [h for h in out if any(text.strip() for text in h["lines"])]


def defined_functions(lines):
    return [m.group(1) for text in lines for m in [re.match(r"\s*(?:async\s+)?def\s+(\w+)", text)] if m]


def routes_of(path, head, functions):
    """Route paths declared on the changed functions (used to find their tests)."""
    try:
        source = git("show", f"{head}:{path}")
    except subprocess.CalledProcessError:
        return []
    found = []
    for name in functions:
        match = re.search(r"((?:^@[^\n]*\n)+)(?:async\s+)?def\s+" + re.escape(name) + r"\(", source, re.M)
        if match:
            found += re.findall(r"\.route\(\s*[\"']([^\"']+)", match.group(1))
    return found


def area_for(name, table):
    for pattern, area in table:
        if re.search(pattern, name, re.I):
            return area
    return None


def classify(base, head):
    files = changed_files(base, head)
    reasons, areas, search_terms, test_files, frontend_files = [], set(), set(), set(), []
    if not files:
        return {"base": base, "head": head, "tier": 2, "reasons": ["no changes found; risk cannot be determined"],
                "areas": [], "files": [], "backend_tests": [], "frontend_files": []}
    for path in files:
        if DOC_ONLY.search(path) and not path.startswith(("backend/", "frontend/src/")):
            areas.add("docs")
            continue
        hit = area_for(path, TIER2_PATHS)
        if hit:
            reasons.append(f"{path}: {hit}")
            continue
        if path.startswith("backend/tests/"):
            if path.endswith(".py") and Path(path).name.startswith("test_"):
                test_files.add(path[len("backend/"):])
            continue
        if path.startswith("frontend/"):
            areas.add("frontend")
            if path.startswith("frontend/src/") and re.search(r"\.(jsx?|tsx?|css)$", path):
                frontend_files.append(path)
            continue
        if path in SHARED_MODULES:
            for hunk in hunks(base, head, path):
                body = "\n".join([hunk["function"], *hunk["lines"]])
                escalated = area_for(body, ESCALATING_SYMBOLS)
                where = hunk["function"] or "module level"
                if escalated:
                    reasons.append(f"{path} ({where}): {escalated}")
                    continue
                names = [hunk["function"], *defined_functions(hunk["lines"])]
                area = next((a for a in (area_for(n, FUNCTION_AREAS) for n in names if n) if a), None)
                if not area:
                    reasons.append(f"{path} ({where}): workflow cannot be determined")
                    continue
                areas.add(area)
                for name in filter(None, names):
                    search_terms.add(name)
                for route in routes_of(path, head, filter(None, names)):
                    search_terms.add(re.sub(r"^/+", "", re.sub(r"<[^>]+>/?", "", route)).rstrip("/"))
            continue
        if path.startswith("backend/app/") and path.endswith(".py"):
            area = area_for(path, FILE_AREAS)
            if not area:
                reasons.append(f"{path}: workflow cannot be determined")
                continue
            areas.add(area)
            module = path[len("backend/"):-3].replace("/", ".")
            search_terms.update({module, module.rsplit(".", 1)[-1]})
            continue
        reasons.append(f"{path}: not covered by the tier rules")

    reasons = list(dict.fromkeys(reasons))
    product_areas = sorted(a for a in areas if a not in ("docs", "frontend"))
    if len(product_areas) > 1:
        reasons.append(f"change spans more than one workflow: {', '.join(product_areas)}")

    selected = set(test_files)
    if search_terms:
        terms = sorted(t for t in search_terms if len(t) >= 6)
        for test in sorted((BACKEND / "tests").rglob("test_*.py")):
            body = test.read_text(encoding="utf-8", errors="ignore")
            if any(term in body for term in terms):
                selected.add(str(test.relative_to(BACKEND)))
    journeys = sorted({j for a in product_areas for j in JOURNEYS.get(a, [])})
    if product_areas and not journeys:
        reasons.append("no customer-journey coverage is mapped for this workflow")
    selected.update(journeys)
    if product_areas:
        selected.add("tests/test_ai_reply_patterns.py")
    selected = sorted(p for p in selected if (BACKEND / p).exists())

    return {
        "base": base, "head": head, "tier": 2 if reasons else 1, "reasons": reasons or ["localized change"],
        "areas": sorted(areas), "files": files, "backend_tests": selected, "journey_tests": journeys,
        "frontend_files": frontend_files,
    }


def _run(label, cmd, cwd, env=None):
    start = time.time()
    print(f"--- {label}: {' '.join(cmd)}", flush=True)
    result = subprocess.run(cmd, cwd=cwd, env={**os.environ, **(env or {})})
    status = "passed" if result.returncode == 0 else "failed"
    print(f"--- {label} {status} in {time.time() - start:.0f}s", flush=True)
    return status


def run(base, head, evidence_out, minimum_tier):
    if git("rev-parse", "HEAD").strip() != git("rev-parse", head).strip():
        sys.exit(f"check out {head} before running its checks")
    if git("status", "--porcelain", "--untracked-files=no").strip():
        sys.exit("the working tree has uncommitted changes; the checks must run on the committed tree")
    result = classify(base, head)
    tier = max(result["tier"], minimum_tier)
    python = os.environ.get("JASPEN_TEST_PYTHON", sys.executable)
    pytest = [python, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    env = {"PYTHONPATH": "."}
    lines = {"release_sha": git("rev-parse", head).strip(), "base_sha": git("rev-parse", base).strip(),
             "tier": str(tier), "tier_reasons": "; ".join(result["reasons"]),
             "areas": ",".join(result["areas"]) or "none"}

    if tier == 1:
        lines["focused_backend"] = (
            _run("focused backend", pytest + result["backend_tests"], BACKEND, env) if result["backend_tests"]
            else "not_applicable")
        lines["journey"] = (
            _run("customer journeys", pytest + result["journey_tests"], BACKEND, env) if result["journey_tests"]
            else "not_applicable")
    else:
        lines["full_backend_sqlite"] = _run("full backend (SQLite)", pytest, BACKEND, env)
        pg = os.environ.get("TEST_DATABASE_URL", "")
        lines["full_backend_postgres"] = (
            _run("full backend (PostgreSQL)", pytest, BACKEND, env) if pg.startswith("postgresql")
            else "not_run (set TEST_DATABASE_URL; otherwise GitHub CI must be green)")
    if result["frontend_files"] or tier == 2:
        npx = ["npx", "react-scripts", "test", "--watchAll=false"]
        if tier == 1:
            npx += ["--findRelatedTests", *[str(REPO_ROOT / p) for p in result["frontend_files"]]]
        lines["frontend"] = _run("frontend tests", npx, FRONTEND, {"CI": "true"})
        if lines["frontend"] == "passed":
            lines["frontend"] = _run("frontend build", ["npm", "run", "build"], FRONTEND)
    else:
        lines["frontend"] = "not_applicable"
    lines["secret_scan"] = _run("secret scan", [python, "scripts/scan_secrets.py", "--history-range",
                                                f"{base}..{head}"], REPO_ROOT)

    Path(evidence_out).write_text("".join(f"{key} {value}\n" for key, value in lines.items()), encoding="utf-8")
    failed = [key for key, value in lines.items() if value == "failed"]
    print(f"Tier {tier}. Evidence written to {evidence_out}.")
    if failed:
        sys.exit(f"checks failed: {', '.join(failed)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("classify")
    c.add_argument("base")
    c.add_argument("head")
    c.add_argument("--json", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("base")
    r.add_argument("head")
    r.add_argument("--evidence-out", required=True)
    r.add_argument("--tier", type=int, choices=(1, 2), default=1, help="raise the tier (never lowers it)")
    args = parser.parse_args()
    if args.command == "classify":
        result = classify(args.base, args.head)
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"tier {result['tier']}")
            for reason in result["reasons"]:
                print(f"reason {reason}")
            print(f"areas {','.join(result['areas']) or 'none'}")
            for test in result["backend_tests"]:
                print(f"backend_test {test}")
            for path in result["frontend_files"]:
                print(f"frontend_file {path}")
    else:
        run(args.base, args.head, args.evidence_out, args.tier)


if __name__ == "__main__":
    main()
