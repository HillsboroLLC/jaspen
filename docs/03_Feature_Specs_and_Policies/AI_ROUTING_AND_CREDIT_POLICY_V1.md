# Jaspen AI Routing and Credit Policy v1

Status: development-only; both policies default to `shadow`.

Billability was clarified on 2026-11-11 (founder-approved, delivery-based; see
`docs/03_Feature_Specs_and_Policies/billing/lifecycle-specification.md` D06) and amended on 2026-11-16:
a delivered response stays billable when it arrives after the original
deadline while its reservation lease is live, and every member has an
individual fair-use allowance (D22). On 2026-11-17 it was further clarified:
a successful response is always preserved and delivered, and when its
reservation lease lapsed it is delivered without a charge; a member's token
allowance counts only verified, delivered usage. Live billing behavior is unchanged until
the approved AI usage integration phase.

## Policy

- Claude is primary. Gemini is the only core failover provider.
- Customer plan does not determine model capability, with one approved,
  Free-only exception (see "Free model policy" below). No paid plan's routing
  depends on its plan.
- Jaspen selects a route from the operation type, requested work, consequence,
  ambiguity, context size, attachments, alternatives, and validation failures.
- Public credits map at 3,600 credits per provider dollar. The existing ledger
  retains 1,000 internal units per displayed credit.
- A customer-visible operation is charged once, only when its response is
  delivered, at the delivering provider attempt's actual billable usage.
  Undelivered attempts, failed fallback attempts, and internal support calls
  are Jaspen-absorbed costs recorded with audit evidence. Response quality never
  determines billability.
- Free, test, admin/unlimited, promotional, fully-comped, anonymous public
  intake, and internal use is classified explicitly as subsidized. It is not
  treated as revenue-backed margin.
- Purchased credit packs are persistent, non-expiring lots. Monthly resets do
  not remove them; refunds and disputes reverse only unused value and retain
  the transaction history.

## Automatic routes

| Class | Primary | Fallback |
| --- | --- | --- |
| Routine | Claude Haiku | Gemini Flash |
| Standard judgment | Claude Sonnet | Gemini Pro, then Gemini Flash |
| Structured/consequential | Claude Sonnet | Gemini Pro, then Gemini Flash |
| Exceptional depth | Claude Opus | Claude Sonnet, then Gemini Pro |

Opus is reserved for multiple depth signals; prompt length alone is not enough.

A call and its credit hold use one governed route plan. The hold is priced at
the first route that plan gives the call (`_operation_route_plan` for
operations, `_conversation_route_plan` for chat turns), from what is known
before the call. When the prompt is not built yet, the work keeps its
operation's class and is never treated as a short routine turn. When no route
can be told, the hold covers the costliest configured model (fail safe). Holds
never change a charge: the delivered call's actual usage is charged.

## Free model policy (Free-only exception)

Approved 2026-12-05 by the founder for a staging-only, three-arm comparison.
It applies to Free accounts only; every paid plan keeps the automatic routes
above. Production runs `current`; any other value outside staging needs the
founder's approval.

`JASPEN_FREE_MODEL_POLICY`:

| Value | Free routing |
| --- | --- |
| `current` (default; also any unset or unknown value) | The automatic routes above, unchanged |
| `haiku` | Every call on Claude Haiku (Gemini Flash only as the outage fallback) |
| `haiku_sonnet_scoring` | Haiku, except the scoring call (`scorecard_generation`, `score_next`, `score_batch`) on Claude Sonnet |

"Free" means the billed organization holds an authoritative (modern) Free
entitlement. A legacy-billed account, an account with no known customer, a
member who is not active in the billed organization, or a failed plan lookup
is never moved by the policy. Each affected call records `free_model_policy`
(policy, operation, model) in its routing decision, and its credit hold is
priced at the policy's model.

## Billed organization and plan

Model policy, the Gemini privacy check, tool gates and context budgets read one
plan answer: `billed_plan` (`app/billing_runtime_readers.py`). The billed
organization is the one billing charges (`operation_organization_id`): the
thread's project organization, else the member's context organization, which
inside an AI turn or the billing worker is the organization that turn
authorized. A plan lookup never reads a project itself: callers pass the
organization of the project they have already authorized, and without one
`billed_organization_id` uses the context organization. The plan is that organization's modern entitlement; on legacy
billing, the member's own effective plan. The shared AI operation boundary
(`execute_customer_operation`) and the billing worker name the billed
organization in the AI customer scope, so a call's routing, its hold and its
charge all refer to the same organization.

Gemini privacy (the key's free tier) withholds Gemini when any record marks the
work as a Business or Enterprise customer's: the billed organization's
entitlement or stored plan, or the member's active organization's stored plan.
A stale record can only add protection.

## Audit boundary

`ai_operations` stores the customer-visible operation and its one settlement.
`ai_provider_attempts` stores every known provider attempt. Each operation keeps
the route class/reason, selected and final provider/model, failover/escalation,
successful and total known cost, projected and charged credits, subsidized
status, and router/policy versions.

If a failed provider attempt returns usage, the ledger records its actual
cost. If it does not, the gateway records a conservative token/cost estimate,
labels the estimate method, and marks that cost as Jaspen-absorbed. A timeout
or missing response is not assumed to be billable; uncertain usage is
reconciled against provider records and never charged to the customer.

Customer-visible operations accept `X-Jaspen-Idempotency-Key`. The shared
runtime claims a namespaced operation before generation and replays its stored
successful result on retry. The tool-capable streaming conversation boundary
is the documented exception to the generic executor: it uses the same router,
provider adapters, pricing, settlement, and audit ledger, but keeps a bounded
durable response cache in the thread because its tool loop must stream partial
events. In both paths a completed retry does not generate or charge again.
Anonymous public intake is non-billable and deliberately does not retain a
durable response replay; this keeps visitor chat content out of the operation
result cache.

## Gateway coverage

- Authenticated chat, reports, insights, connector generation, scorecards,
  scorecard assistants, portfolio analysis, score batches, and execution-plan
  generation use the shared governed runtime or the governed streaming
  conversation boundary.
- Anonymous public-intake chat uses the system runtime and is classified as
  `public_intake`; it never debits a customer.
- Feedback digests and user-memory extraction use the system runtime and are
  classified as `internal`.
- Decision-impact narrative model generation is retired. The current
  deterministic narrative remains authoritative; the dormant model seam is
  retained only for test compatibility and returns no model content.
- Legacy direct-Anthropic fallbacks have been removed. A deterministic
  heuristic response may be used when no provider is configured or all routes
  fail; it is explicitly marked `degraded` and is not a hidden provider call.

## Runtime controls

- `JASPEN_AI_ROUTER_MODE=shadow|active|off`
- `JASPEN_CREDIT_POLICY_MODE=shadow|active|off`
- `JASPEN_FREE_MODEL_POLICY=current|haiku|haiku_sonnet_scoring` (Free only;
  see above)

The served application (`wsgi.py`) sets the router to `active` when the
variable is unset; the application factory alone defaults to `shadow`.
Operations settled by the modern billing ledger record the router mode that
chose their models and `policy_mode=phase12`.

Default is `shadow`. In shadow mode, the legacy route and legacy charge remain
customer-visible while the proposed route and 3,600-credit charge are recorded.
The two controls must be activated separately after production-like shadow
validation; changing one must not implicitly change the other.

## Promotion gates

1. Apply migration `a7c9e2f4b610` to a recent PostgreSQL production clone.
2. Confirm row counts and numeric balances are unchanged.
3. Run representative logged-in operations in shadow with real Claude/Gemini
   credentials and verify the operation/attempt ledger.
4. Compare quality, latency, failover, and projected charges by route class.
5. Confirm every configured model has a conservative provider-price entry.
6. Activate the router first while leaving credit policy in shadow.
7. Observe quality/failover; then activate the credit policy separately.
8. Keep Pluto/Orbit/Titan visible until the replacement UI is validated.

Do not promote by toggling both policies and migrating the database in one step.

## Margin interpretation

The 3,600-credit conversion guarantees the intended direct-cost floor for the
successful customer-visible completion at current catalog economics. It cannot
guarantee that every individual request retains a 90% all-in margin after an
expensive failed provider attempt because the customer is charged only once.
The ledger therefore reports successful cost and Jaspen-absorbed attempt cost
separately. Production activation requires observing the failure distribution
in shadow mode and applying operational retry/circuit-breaker limits if the
aggregate paid-workflow margin falls below target.
