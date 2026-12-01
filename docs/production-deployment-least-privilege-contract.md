# Production deployment least-privilege contract

Status: repository safeguards and host-side templates are implemented locally.
The live host is not claimed compliant, and this document does not authorize a
production change. `production-security-cutover.md` lists the administrator
cutover and verification that remain.

## Identities

| Identity | May | Must not |
|---|---|---|
| GitHub production environment | Release an approved `main` revision through the production workflow | Expose deployment values to pull requests or unapproved jobs |
| Deployment account | Fast-forward the approved checkout and invoke fixed migration and restart operations | Read database credentials, obtain a general root shell, alter arbitrary services, or deploy an unapproved revision |
| Application runtime account | Run `gunicorn-sekki.service` and read only the runtime database credential | Log in interactively, use sudo, run migrations, or read the migration credential |
| Database migration account | Run the approved migration operation and read only the migration credential | Run the application, log in interactively, or expose the credential to the deployment shell |
| Database application role | Read and modify application data and use required sequences | Create schemas or objects, own production objects, inherit the migration role, or grant privileges |
| Database migration role | Own and migrate the application schema and grant the documented runtime defaults | Serve application traffic or be used by the runtime service |

## Required boundaries

1. The runtime and migration database URLs name different logins and the same host, port, and database. Each database URL credential file is owned by its corresponding service identity and is mode `0600`, as enforced when it is read. `/etc/jaspen/runtime.env` and `/etc/jaspen/migration.env` contain references and non-secret settings; they are owned by `root`, grouped to their corresponding service identity, and mode `0640`.
2. The deployment account owns neither credential file. Any allowed privilege escalation names a root-owned wrapper, fixed working directory, fixed service unit, and fixed command; it accepts no caller-controlled command or path.
3. A migration failure prevents restart. The currently running service remains untouched when checkout, dependency installation, or migration fails.
4. Production releases come only from protected `main`, through a protected GitHub Environment with human approval and environment-scoped deployment values. The workflow token is read-only unless a reviewed step proves a narrower additional permission is necessary.
5. SSH host identity is pinned from an administrator-verified public host key. A key mismatch stops the deployment before authentication.
6. Deployment logs and errors never contain private keys, database URLs, access tokens, or credential-file contents.
7. Runtime customer-data paths remain in the existing checkout for this cutover. They are ignored by Git, owned by `jaspen-app`, writable only where the systemd drop-in explicitly allows writes, and are never modified by deployment repository operations.

## Verification boundary

Automated repository tests cover workflow structure, fail-closed ordering,
credential separation, child-process isolation, runtime-environment restoration,
and sanitized command-line failure. They do not prove live GitHub protection,
host account membership, file ownership, sudo policy, or PostgreSQL grants.
Those controls require an administrator-reviewed, read-only live verification
before any cutover.

The existing deployment path remains in place until a separately approved
replacement satisfies this contract and has a tested rollback path.

## Routine release procedure

This procedure uses the current GitHub and Vercel integration while the host
cutover is pending. Use the [cutover runbook](production-security-cutover.md)
for separately approved host or credential changes.

### Prepare and verify

1. Confirm the release base and candidate SHA. Work in a separate worktree.
   Compare the candidate against the live release and its target branch, and
   check for unrelated commits, environment changes, and migrations. Push only
   the authorized `codex/*` branch and open a draft against the approved
   target. Production releases target `main`.
2. Read the PR, commits, checks, and failing job logs through the GitHub
   connector. Use Git for authorized branch pushes. If a routine PR write is
   unavailable through the connector, use the signed-in GitHub browser for
   draft creation, PR description edits, and marking ready. Check the PR URL,
   head SHA, base, and resulting state after each write. An account that can
   administer a repository can still have an integration with fewer privileges.
3. Run the related tests and build, and watch CI. If checks fail, compare the
   exact failures against the unchanged base. Record reproduced baseline
   failures separately from candidate regressions. Stop for the release owner's
   decision before advancing a release with failed checks or a changed
   candidate. Required GitHub checks and branch rules remain in force.
4. Use an isolated preview with a disposable database when the release changes
   persisted behavior. For browser and API changes, exercise desktop and
   mobile, confirm the successful API response in the browser, and test the
   relevant disabled or failure states. Rehearse any migration from the
   expected live revision. For a same-origin preview, direct the frontend API
   base to the preview HTTPS origin and use the preview's own database.
   Use approved temporary infrastructure and remove the preview after testing.
   The [giveaway handoff](GIVEAWAY_OPERATIONS.md#release-from-main) documents
   the campaign-specific checks.
5. Run the read-only operator's `prod`, `deploys`, and `vercel` checks as
   applicable. Invoke `jaspen-ops` directly by its literal absolute path with
   the managed escalation setting. Use `selfcheck` when diagnosing the
   operator. Record only the release SHA, service state, current revision, or
   build status needed for the release. Confirm the current GitHub production
   reviewer, bypass setting, and permitted branch in repository settings.
   Separately verify the Vercel production branch and domain auto-assignment.
   A successful Vercel build alone does not establish how it reaches the live
   domain.
6. Put the candidate SHA, scope, test results, deployment order, and rollback
   reference in the PR. Mark it ready after required checks and any owner
   decisions are recorded. Leave the production merge and approval to the
   release owner.

### Publish and verify

- The GitHub backend job runs on `main` in the `production` environment and
  waits for Lydia's approval. If Vercel tracks `main` with automatic production
  domain assignment, the merge can publish the frontend independently. For
  that setup, confirm Lydia authorizes frontend publication by merging and
  that the release is safe while the backend is still on the previous SHA.
  If publication is manual, Lydia promotes the matching Vercel build after
  the backend is healthy. Keep the verified settings in place for the release.
- After Lydia approves the release, monitor the existing jobs to completion
  with GitHub and the operator. Match the deployed release to the merge, confirm
  the live revision and service state when applicable, and smoke-test the
  public feature. Report the first actionable failure and the documented
  rollback. Rollback also needs approval.
- Lydia retains production deployment approvals and approval for purchases,
  billing changes, and sensitive credential operations. Routine authorized
  branch, PR, CI, preview, and documentation work uses the paths above.

### Access failures

- A GitHub connector write can return HTTP 403 even when its repository
  metadata shows admin permissions. Use the signed-in GitHub browser for the
  authorized routine action. If controls fail to load, check whether GitHub
  page assets are blocked. Restore only access to the observed GitHub UI
  asset host, \`github.githubassets.com\`, through the managed allowlist. Do not expand repository or
  credential permissions for an asset failure.
- If the operator still reports a sandbox denial after a direct escalated
  invocation, report the specific failed command. The Mac policy owner can
  restore the existing command-scoped execution rule in the effective
  managed profile and verify it in a fresh session. Keep direct reads of
  credential stores blocked. Until the rule works, Lydia can run the single
  required operator command in Mac Terminal and return its status fields.
- Use the browser's manual handoff for login or step-up authentication when
  required. Keep purchased resources, billing, credential changes, and live
  branch controls outside routine release preparation.
