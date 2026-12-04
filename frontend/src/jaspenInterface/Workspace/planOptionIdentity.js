// Which option (scorecard) an execution plan belongs to.
//
// A plan names its option at the top level (`scorecard_id`) and, for plans built
// after the decision-basis snapshot shipped, again in `decision_basis.scorecard_id`.
// Some supported plans carry only the second. When both are present they must agree:
// a plan whose two identities disagree is not attributed to either option.
export function resolvePlanOptionId(plan) {
  if (!plan || typeof plan !== 'object') return null;
  const top = String(plan.scorecard_id ?? '').trim();
  const basis = plan.decision_basis && typeof plan.decision_basis === 'object'
    ? String(plan.decision_basis.scorecard_id ?? '').trim()
    : '';
  if (top && basis && top !== basis) return null;
  return top || basis || null;
}

/** True only when the plan resolves to exactly the open option. */
export function planBelongsToOption(plan, option) {
  const planOptionId = resolvePlanOptionId(plan);
  const optionId = String(option?.id || option?.analysis_id || '').trim();
  return Boolean(planOptionId && optionId && planOptionId === optionId);
}
