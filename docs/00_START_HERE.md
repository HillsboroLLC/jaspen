# Code documents: start here

For anyone changing Jaspen, human or AI. Read in this order. The coding rules are in `AGENTS.md` in the main folder; coding tools load that file on their own.

## Read before every change

1. `AGENTS.md`: the working rules. The most important is **Connected changes: no patchwork**. Jaspen must stay one cohesive app: trace what is connected, fix the cause once in the shared place, and never stack a fix on a fix.
2. `docs/01_Foundation/01_JASPEN_CONSTITUTION.md`: the principles every feature must reinforce.
3. `docs/01_Foundation/02_JASPEN_PRODUCT_CONTRACT.md`: how Jaspen behaves and how it is built.

If a task conflicts with any of these, stop and ask Lydia.

## Then read what your task needs

| If you are | Read |
|---|---|
| Setting up, running or testing the app | `docs/02_Architecture_and_Setup/01_DEVELOPMENT.md` |
| Changing scoring, trade-offs, plans or how a decision is reasoned | `docs/01_Foundation/03_JASPEN_DECISION_INTELLIGENCE_FRAMEWORK.md` |
| Changing how parts of the app fit together | `docs/02_Architecture_and_Setup/02_ARCHITECTURE_VISION.md` |
| Changing the database | `docs/02_Architecture_and_Setup/03_production-database-migrations.md` |
| Changing how production is deployed or secured | `docs/02_Architecture_and_Setup/04_production-security-cutover.md`, then `05_production-deployment-least-privilege-contract.md` in the same folder |
| Changing AI model choice or what an AI reply costs | `docs/03_Feature_Specs_and_Policies/AI_ROUTING_AND_CREDIT_POLICY_V1.md` |
| Changing plans, credits, payments or the billing ledger | `docs/03_Feature_Specs_and_Policies/billing/README.md` |
| Changing the Decision Impact Report | `docs/03_Feature_Specs_and_Policies/DECISION_IMPACT_REPORT_SPEC.md` |
| Changing the RFP kit | `docs/03_Feature_Specs_and_Policies/RFP_MVP_SPEC.md` |
| Changing memory across sessions | `docs/03_Feature_Specs_and_Policies/cross-session-memory-next-phase.md` |
| Changing a public calculator | The matching workbook in `docs/04_Calculator_Workbooks/` |
| Changing an article | `docs/05_Article_Drafts/README.md` |

`docs/06_Background/` explains why older parts of the code look the way they do. It is not a plan to follow.

If a feature document disagrees with the Foundation documents, the Foundation wins. Feature documents can be older than the code, so check the code too.

## Before you say you are done

Follow the "After editing" and "Report it" steps under **Connected changes** in `AGENTS.md`.

## Where new documents go

- **Needed to build or maintain the code:** the matching numbered folder here. Add it to the table above.
- **Anything else** (business, sales, marketing, pricing studies, reviews, prompts, handoffs): Lydia's private `~/Jaspen` folder, never here. This project is public on GitHub.
- **No loose files** in `docs/` or in the main folder.

## Older paths

Some code comments and older notes still use the old locations. File names are the same, apart from a number in front of some.

| Old | Now |
|---|---|
| `docs/JASPEN_*.md` | `docs/01_Foundation/` |
| `docs/DEVELOPMENT.md`, `docs/ARCHITECTURE_VISION.md`, `docs/production-*.md` | `docs/02_Architecture_and_Setup/` |
| `docs/DECISION_IMPACT_REPORT_SPEC.md`, `docs/cross-session-memory-next-phase.md`, `docs/pricing/AI_ROUTING_AND_CREDIT_POLICY_V1.md`, `docs/specs/RFP_MVP_SPEC.md` | `docs/03_Feature_Specs_and_Policies/` |
| `docs/specs/billing/` | `docs/03_Feature_Specs_and_Policies/billing/` |
| `docs/utilities/*.xlsx`, `docs/marketing/*.xlsx` (calculators) | `docs/04_Calculator_Workbooks/` |
| `docs/marketing/article-drafts/` | `docs/05_Article_Drafts/` |
| `docs/STUDIO_BUILD_PLAN.md`, `docs/peer-scorecard-migration-audit.md` | `docs/06_Background/` |
| Other `docs/specs/` files | `~/Jaspen/02_Product_and_Website/Engineering_Records/` |
