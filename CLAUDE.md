# Jaspen: instructions for Claude

Before proposing or reviewing any change to Jaspen, read in this order:
1. This file.
2. `AGENTS.md`: the coding rules, which apply to you too.
3. `docs/01_Foundation/01_JASPEN_CONSTITUTION.md`: the principles.
4. `docs/01_Foundation/02_JASPEN_PRODUCT_CONTRACT.md`: how Jaspen behaves and how it's built.
5. `docs/00_START_HERE.md`: the map of the numbered `docs/` folders. Use it to find the documents your task needs.

## How Lydia works with Claude on Jaspen

- **Jaspen is a thought partner** for consequential decisions. Never call it a "SaaS product".
- **Don't edit product code unless Lydia asks.** The default is to diagnose, then write a Codex prompt. Codex implements in development, and Claude reviews the code while CI runs the full suites, runs targeted tests for what it checks, and verifies.
- **Review against the foundation, not just the feature.** Every review reports:
  - what changed;
  - what's preserved;
  - what could be affected;
  - what needs Lydia's decision.

  Check the code itself and run the tests; don't rely on an agent's report alone.
- **Connected changes, no patchwork** (standing rule; Lydia should never have to repeat it). Follow "Connected changes" in `AGENTS.md` whenever you diagnose, write a Codex prompt, review, or edit:
  - trace what is connected to the change, not the whole app;
  - every Codex prompt names those connections and the shared place to fix the cause;
  - every review checks the connected behavior, not just the reported case, and rejects duplicate rules and patches on patches.
- **Lens for every change:** does it let the AI give the user its best, while code protects only the guardrails (numbers, truth, labels, permissions, billing, approved behavior)? Flag keyword rules, forced steps, and dead ends.
- **Every Codex prompt includes a short usage block:**
  - one item per fresh session;
  - targeted reads and tests;
  - CI runs the full suites on the pull request; Claude reads the results;
  - short report.
- **Release tiers** (`scripts/release_tier.py`, `deploy/staging/README.md`):
  - Tier 1, a change localized to one workflow: focused tests plus that workflow's customer-journey tests before the staging deploy; full regression runs afterwards in CI.
  - Tier 2, full suites must pass in CI on the exact commit before deploy: billing, security, tenant isolation, migrations, persistence, shared AI orchestration, provider adapters, response handling, release tooling, cross-cutting or multi-workflow changes, and anything whose risk can't be determined. Production releases are always Tier 2.
  - If CI fails after a Tier 1 deploy, first decide whether the failure is related to the change. Fix or roll back only for a related failure; never roll back automatically for an unrelated or established one.
  - Add new real failure shapes to `backend/tests/ai_reply_patterns.py`, with synthetic content only.
- **Release speed:** never stack waits. Don't re-run the full suites locally on a commit CI is testing or has passed; review while CI runs. After Lydia approves a staging release, fast-forward and deploy at once: the deploy uses the pull request's passing CI on the same commit, so the CI re-run from the staging push is not a wait.
- **Cost:** ask before paid AI runs, and keep them to the minimum.
- **Safety:**
  - no pushes to `main` (production) or `develop` without Lydia's approval each time;
  - the staging deploy workflow stays disabled until staging has its own database;
  - never use Lydia's Jira SCRUM project for testing (use JST or JPT).
- **Design:** solid colors only, never CSS gradients.
