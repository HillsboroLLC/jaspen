# Instructions for coding agents working on Jaspen

Read in this order before making any change:
1. This whole file. Pay special attention to "Connected changes: no patchwork".
2. `docs/01_Foundation/01_JASPEN_CONSTITUTION.md`: the principles every feature must reinforce.
3. `docs/01_Foundation/02_JASPEN_PRODUCT_CONTRACT.md`: how Jaspen behaves and how it's built.
4. `docs/00_START_HERE.md`: the map of the numbered `docs/` folders. Use its table to find the documents your task needs, and read those too.

If a task conflicts with any of these, stop and ask. Don't resolve it yourself.

## The core rule

The AI owns the conversation, the user's intent, and the judgment. The code owns the numbers, the truth, permissions, and money. Don't add keyword or phrase-matching rules that decide what a user meant. If code needs intent, have the AI state it explicitly (for example through a tool call) and check that.

## Connected changes: no patchwork

Every change must be cohesive and comprehensive. This applies to every task, including small fixes and corrections, without Lydia having to ask.

- **Before editing, follow the connections.** Trace the behavior through its authoritative data model, persistence, API, transformation, component and styles. Find what calls the code you're changing, what it calls, every other place that does the same job (other AI providers, streaming and non-streaming, chat and workspace, reports and exports), and its tests. Follow only what is connected; don't audit the whole app.
- **Fix the cause once, in the shared place.** Reuse or extend the implementation that owns the behavior. Don't add compensating display logic, competing state, duplicate helpers, redundant fallbacks, unnecessary conditionals, appended CSS overrides, a special case for one symptom, or new architecture when the existing design can be corrected. Remove what the change replaces.
- **After editing, walk the connections again.** Check that each connected piece still makes sense with the change and that nothing that worked before is lost. Add focused regression coverage for the underlying behavior and its neighbors, not only the reported case. Review the final diff for dead code, redundancy, accidental scope expansion, and backward-compatibility risks.
- **What counts as in scope:** connected code that must change for this fix to be complete and consistent is part of the task. Unrelated problems are not: list them, don't fix them. If completing the fix would change approved behavior or grow well beyond the request, stop and ask Lydia.
- If the affected area contains overlapping, contradictory, or accumulated patchwork, **stop before modifying it**. Report the exact files and functions, the conflicting behavior, dependencies and risks, and what a coherent correction would require. Mark it for review and wait for approval; do not refactor, work around, disable, move, or delete it. Independent tasks may continue only when they do not touch that area.
- **Report it:** name the connections you checked, what you changed in each, and anything connected that you left alone and why.

## Working rules

- **Scope:** do only the assigned task, completely, including the connected code it needs (see "Connected changes"). List unrelated problems in your report; don't fix them.
- **Protect approved behavior.** Before changing anything, check what already-approved behavior it could affect. These must keep working:
  - a blank session starts clean (Balanced is the only default; no kit, data source, or carried-over context);
  - workflow steps advance only on real events;
  - plans have 10–18 tasks across 4–6 phases, with decision lineage;
  - decisions are per option, and human-owned fields are never overwritten;
  - per-plan Jira sync behaves as approved;
  - share-link disclosure protections hold;
  - billing charges only for usable results.
- **Ask instead of inventing** any user-facing wording, default, workflow, or product behavior that isn't specified.
- **No paid AI calls** without explicit approval. Use mocked or recorded responses in tests.
- **No production or staging access.** Never deploy, SSH to a server, or change server, database, or hosting settings. Never push to the `staging` branch: a push deploys the staging site. Staging has its own sanitized database, but Claude deploys to it, with Lydia's approval each time. The read-only `jaspen-ops` checks described in `~/.codex/AGENTS.md` are allowed. Verify your work locally (`./scripts/dev_setup.sh`, seed user `dev@jaspen.local`).
- **Database changes are additive,** with a downgrade, and with a server-side default for any new required column.
- **Git:**
  - always work in your own new worktree created from the stated base; never change the branch of, or edit files in, the main checkout (`/Users/ldbailey/Projects/jaspen-git/jaspen`). It's shared with other sessions and with Claude's live checks;
  - commit with `218708865+Bailey-Builds@users.noreply.github.com`;
  - one commit per item;
  - **standing authorization:** you may push your own `codex/*` branches to origin, open pull requests against `develop` or `main`, and monitor their CI checks, without asking first;
  - never push directly to `main` or `develop`, never merge a pull request, and never deploy. Each of these needs Lydia's explicit approval every time;
  - never force-push or rewrite shared history.
- **Never print, log, or commit secrets.**

## Working efficiently (usage is limited)

- Read only the functions you need; use `git grep` rather than opening whole large files (`routes/strategy.py` and `routes/ai_agent.py` are thousands of lines).
- Run only the related tests while working, plus the customer-journey test for the workflow you changed (`python3 scripts/release_tier.py classify <base> HEAD` lists them and the release tier). Don't run the full suites: CI runs them, in parallel shards, on your pull request. Add new real AI reply failure shapes to `backend/tests/ai_reply_patterns.py`, with synthetic content.
- Keep reports short:
  - what changed;
  - what's preserved;
  - what could be affected;
  - tests and results;
  - decisions needed.
