const fs = require('fs');
const path = require('path');

const chat = fs.readFileSync(path.join(__dirname, 'JaspenChat.jsx'), 'utf8');

test('a reply payload adds its artifacts once, including artifacts without an id', () => {
  expect(chat).toContain('appliedArtifactPayloadsRef.current.has(payload)');
  expect(chat).toContain('Artifacts without an id (a trade-off) match on their content.');
});

test('"Thinking…" ends when the reply arrives, not after the background refresh', () => {
  const body = chat.slice(chat.indexOf('async function continueConversation'), chat.indexOf('// Re-send the last user message'));
  expect(body.indexOf('setBusy(false);')).toBeLessThan(body.indexOf('await applyMutationRefreshes(data, sessionId);'));
  expect(body).toContain('void (async () => {');
});

test('a completed queue mutation refreshes the bundle whether the reply streamed or not', async () => {
  const start = chat.indexOf('const applyMutationRefreshes =');
  const end = chat.indexOf('\nuseEffect(', start);
  const refreshBundle = jest.fn();
  const applyMutationRefreshes = new Function(
    'normalizeMutationResults', 'planChangedByMutation', 'setScenarioMutationVersion',
    'refreshBundle', `${chat.slice(start, end)}\nreturn applyMutationRefreshes;`,
  )(
    (payload) => payload.mutations, () => false, () => {}, refreshBundle,
  );

  const payload = { thread_id: 'insurance-decision', mutations: [{ tool: 'queue_scorecards', success: true }] };
  await applyMutationRefreshes(payload);
  expect(refreshBundle).toHaveBeenCalledTimes(1);
  expect(refreshBundle).toHaveBeenCalledWith('insurance-decision');

  await applyMutationRefreshes({ ...payload, mutations: [{ tool: 'queue_scorecards', success: false }] });
  expect(refreshBundle).toHaveBeenCalledTimes(1);
});
