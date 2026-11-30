# JASPEN YouTube giveaway operations and audit handoff

The first campaign is `youtube-500`. Migration seeds it as `COMING_SOON` with
empty dates, policy versions, and prize value. There is no polling of YouTube
and no automatic activation from subscriber count. The public application
uses the server’s status, and all public writes independently recheck it.
The giveaway creates no accounts, leads, subscriptions, or marketing records.

## Local verification and migration

- Use a disposable local database and synthetic entrants. The giveaway tests
  use the existing backend test fixtures and mock the SMTP provider. They
  never deliver email. Run `python -m pytest tests/test_giveaways.py` in
  `backend`, then run the frontend giveaway tests.
- Alembic revision `e61f90b24ca7` follows `a4d7c9e2f105`. It adds
  `giveaways`, `giveaway_entries`, `giveaway_draws`, and `giveaway_audit`.
  No product, account, or billing tables change. Campaign row locks in
  PostgreSQL serialize opening, entry reservation, verification, closing,
  drawing, and retention. Unique entry and draw constraints independently
  enforce campaign-scoped email deduplication and one selection per entrant.
- Roll back application behavior first by keeping both giveaway switches
  disabled and stopping any giveaway mail and retention jobs. Revert the
  application revision before downgrading. `alembic downgrade a4d7c9e2f105`
  drops the four giveaway tables, including the audit trail. Use the downgrade
  freely only with disposable test data. If any operational data exists,
  obtain approval for any preservation, archival, or legal hold before
  dropping tables. Leaving the dormant additive schema in place is the
  data-preserving rollback.

## Release prerequisites

1. Update the proposed gift list and image as items are added. The
   approximate retail value stays TBD during development. Choose and
   announce the 14-day New York entry window only after JASPEN reaches
   500 YouTube subscribers. At activation, publish the gift contents and
   value, confirm the policy effective date, and record explicit sponsor
   approval for opening.
2. Obtain legal review of the rules, address authorization, applicable age-of-majority rules, both policy
   versions, eligibility and exclusions, required disclosures and any
   registration, bonding, winner-list or tax reporting obligations. Final
   prize value, geography, how the giveaway is promoted, and tax year can
   affect those obligations. The draft is based on YouTube's contest policy,
   with no purchase or platform engagement required, a YouTube release, and
   a Community Guidelines reference.
   [YouTube](https://support.google.com/youtube/answer/1620498).
   [New York](https://dos.ny.gov/node/35516).
   [Florida](https://www.fdacs.gov/Business-Services/Game-Promotions-Sweepstakes%20).
   [IRS prize income](https://www.irs.gov/publications/p525).
   [IRS reporting](https://www.irs.gov/businesses/small-businesses-self-employed/am-i-required-to-file-a-form-1099-or-other-information-return).
3. Verify actual processors and disclosures. The repository documents Vercel
   for the frontend and DigitalOcean for the backend. The implementation
   uses the configured PostgreSQL and shared Redis services and the existing
   Flask-Mail SMTP adapter. The live database, Redis, SMTP operator and
   fulfillment provider, their access and retention, and the backup period
   have not been verified. Confirm the authenticated transactional sender,
   permission to use the giveaway reply-to mailbox, and that mailbox's
   monitoring and retention. Archive the approved documents and versions.
4. Obtain an independent audit. Separately approve any configuration, mail
   integration or job scheduling. Use a local sink or mocked SMTP for
   rehearsals. The isolated checkout does not activate any integration.
5. After approval, supply the dedicated Fernet key through the runtime
   secret mechanism, configure the exact HTTPS frontend origin, confirm a
   TLS-enabled existing SMTP sender, then explicitly enable the feature and
   worker. Do not rotate or discard the giveaway key during a campaign or
   while records encrypted with it must be read. Plan key rotation and
   retention separately. Keep production Redis rate limits and trusted
   reverse-proxy client addressing in force. If applicable, set
   `GIVEAWAY_TRUSTED_PROXY` to the immediate proxy IP only after verifying
   that the proxy overwrites `X-Real-IP` from a trusted source and that
   application ingress cannot bypass it. The default ignores forwarded
   headers.

## Release from main

This branch ports only the giveaway onto the current production repository
history. It uses `e61f90b24ca7` as the single giveaway table-creation migration.
Keep the develop-based prototype's `2d6e829bac01` out of shared branches. When
reconciling the production release with development later, carry the
production migration forward and reconcile the migration heads without
running another giveaway table-creation migration.

Before deployment, the authorized operator must confirm that the live
database revision matches the expected parent `a4d7c9e2f105`. Stop for
review if it differs. Test the exact candidate in an isolated preview with
an explicitly configured `REACT_APP_API_BASE` for a disposable backend and
database. Allow only the exact preview backend origin in the preview security
policy and confirm a successful status response in the browser. The default
coming-soon display also appears when the status request fails, so rendering
alone cannot verify connectivity. Keep the disabled shared staging environment
separate. Merging the release PR to `main` triggers deployment and requires
independent audit and the sponsor's explicit approval.

## Administrator workflow

Use the existing authorized JASPEN global administrator session and its
standard JWT CSRF protection for cookie requests. The administrator-only API
base is `/api/v1/admin/giveaways/youtube-500`. Do not place JWTs, entry
information, or addresses in command lines, screenshots, tickets or logs.
The giveaway has no separate admin login.

| Route or action | Use |
| --- | --- |
| `GET /` | Review dates, entry and verified counts, duplicate and suspicious submission totals, and latest selection status. |
| `POST /actions/open` | Explicitly approve `milestoneReached`, `rulesApproved`, `privacyApproved`, `entrySystemTested`, `prizesPublished`, and `sponsorAddressApproved`. Record the `sponsorApprovalReference`. Supply `opensAt`, `closesAt`, and `effectiveAt` with offsets, approved `rulesVersion` and `privacyVersion`, `prizeValueCents`, `prizeItems` as name/description objects, and approved public `serviceProviders` and `backupRetention` text. The server enforces a 14-calendar-day window in America/New_York. Schedule future opening after authorization so the confirmed disclosures can be reviewed before entries begin. |
| `POST /actions/close` | Cancel a scheduled opening or close explicitly if needed. The configured deadline stops writes even without this action. Refer any early closure to the sponsor and counsel. |
| `GET /overlaps` and `GET /pool` | Review possible same-name/state overlaps and the verified eligible pool by opaque ID after closing. Both accept a nonnegative `offset`. Review signals through approved operator procedures. A match alone is insufficient evidence of fraud. |
| `POST /actions/exclude-entry` | Supply `entryId` and an approved reason of `duplicate`, `ineligible`, `fraud`, or `guidelines`. Require evidence before exclusion. |
| `POST /actions/draw` | Draw within three New York calendar days of closing. Start with an empty JSON object. For alternates, supply `previousDrawId` after the previous selection is recorded as declined, ineligible, or past the response deadline. |
| `GET /selection` | Review the current potential winner through an audited, non-cacheable response. It contains contact information and, once collected, any address still needed for fulfillment. |
| `POST /actions/authorize-notification` | After review, authorize notification of the exact `drawId`. An operator sends the notice from the approved mailbox and then calls `record-notification` with the exact `drawId` and actual `sentAt`. No winner email is sent by the application. |
| `POST /actions/record-response` | Supply `drawId` and actual `receivedAt` within seven calendar days of notification. Record `declined`, `ineligible`, or `no-response` with `drawId` as appropriate. The last action is refused until the response window expires. |
| `POST /actions/confirm-eligibility` | Confirm age, residency and other eligibility for the responding `drawId`. Do not place verification documents or tax identifiers in the giveaway database. |
| `POST /actions/record-shipping` | After confirmation, provide `drawId`, `line1`, optional `line2`, `city`, `state`, and `postalCode`. Standard U.S. shipping is paid by Jaspen. Target fulfillment within 30 calendar days of receipt. |
| `POST /actions/record-fulfillment` | Record shipping completion for `drawId`. This removes the operational address. Any required legal records must be handled through the sponsor's approved records process. |
| Privacy actions | `withdraw-entry` takes the normalized `email` of a verified privacy requester. `set-entry-hold` takes `email` and boolean `hold`. `retention-hold` takes a boolean `hold` for the campaign. `purge-unsuccessful` takes an empty JSON object. `purge-winner` takes the fulfilled `drawId`, after the approved records period. |

## Mail, abuse, and retention

- Run the reviewed `flask --app app:create_app giveaway-deliver youtube-500`
  as a bounded worker through the approved runtime identity. Schedule
  frequent invocations while open only after approval. An entry and its
  encrypted mail payload are committed together. The worker claims a payload
  before SMTP, sends outside the database lock and removes the payload from
  the queue. If a worker or SMTP fails, the entrant can request a new link.
  Configure monitoring for failed delivery and queue lag during rehearsal.
  The registration response never reveals whether an email already exists.
  A complete retry can refresh a pending submission after the cooldown.
  Confirmed entries cannot be overwritten by resubmitting.
- Verification uses a randomness-backed, 256-bit opaque token in the link
  fragment. The raw token is never stored in plaintext. The entry stores its
  SHA-256 digest, with the delivery copy encrypted until claimed. Verification
  is a same-origin-checked JSON POST. The fragment is removed from browser
  history and redacted from telemetry. Resending rotates the token, with a
  two-minute cooldown and five issues per 24 hours per address. Tokens expire
  after 24 hours or at closing, whichever comes first.
- The anonymous endpoints combine a honeypot, IP burst limits, shared
  submission limits, and email ownership verification. No raw IP is stored
  on entrant records. A shared network is never grounds for exclusion.
  A keyed normalized email marker enforces the database uniqueness rule.
  A separate keyed name/state match supplies a review signal. Name and state
  cannot reliably identify a person across multiple emails or aliases.
  Operators verify eligibility and investigate plausible overlap before
  the drawing. Rehearse rate limits with the expected traffic and evaluate
  whether stronger bot protection is justified before allowing entries.
- The random drawing records the ordered pool of opaque IDs, count, hash,
  unbiased random index, selected ID, time, and actor. Once the operational
  pools are purged, only the digest, count, selected opaque ID, index, and
  event trail remain. Independent audit should inspect a sample before raw
  pool cleanup and check that a retry cannot replace a valid selection.
- Use the authorized privacy mailbox to verify access, correction and
  deletion requests. Delete unnecessary personal data promptly, reject
  underage entries, and document any withdrawal or legally mandated hold.
  A withdrawal during entry erases the contact information while retaining
  a keyed duplicate marker and limited administrative evidence until purge.
- Run `flask --app app:create_app giveaway-retention youtube-500 --actor <service-identity>`
  between 89 and 90 New York calendar days after close and monitor it to
  completion by day 90. The administrator endpoint has the same behavior.
  The sweep deletes unsuccessful entries and removes raw drawing pools.
  It preserves the unresolved potential winner or confirmed winner and any
  legal holds. Resolve pending selection and any alternates in time to
  meet that schedule. Run winner purge manually when all fulfillment, tax,
  and legal retention requirements have ended.
- Live backup duration and any mail-provider or carrier copies remain
  unverified. A row delete does not remove older backups. Before opening,
  document backup expiration, operator access controls, how to reconcile the deletion and legal-hold trail with
  restored data before restoring public traffic, and how to
  handle copies in the giveaway mailbox and fulfillment processor.

## Independent audit handoff

Review the code and migration from the isolated branch. Use a disposable
PostgreSQL database and simulated SMTP. Specifically rehearse simultaneous
entries, resends, verification, close/draw requests, and alternate selection.
Confirm exclusion reasons, CSRF requirements, secrets and telemetry scrubbing,
private winner access, destruction under retention, Redis and proxy limits,
and the separation from product and marketing records. Rehearse mail delivery
and expiration, TLS and frontend CORS in an approved isolated environment.
Exercise failure and restore procedures, including replaying deletions after
a backup restore. Record acceptance before any integration or deployment
approval.
