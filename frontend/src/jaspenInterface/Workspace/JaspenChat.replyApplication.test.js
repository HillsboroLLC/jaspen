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

test('a queued journey reports each option while it is pending and while its saved card loads', async () => {
  const start = chat.indexOf('const drainScoreQueue =');
  const end = chat.indexOf('\nconst handleScoreFresh', start);
  const scoreDrainingRef = { current: false };
  const setBatchScoring = jest.fn();
  const showToast = jest.fn();
  const scoreNext = jest.fn().mockResolvedValueOnce({ scorecard: { id: 'employer-card' } })
    .mockResolvedValueOnce({ ok: false, error: 'Scorecard could not be saved.' });
  const refreshBundle = jest.fn().mockResolvedValue();
  const drainScoreQueue = new Function(
    'scoreDrainingRef', 'setBatchScoring', 'Jaspen', 'refreshBundle', 'setMessages', 'showToast',
    `${chat.slice(start, end)}\nreturn drainScoreQueue;`,
  )(scoreDrainingRef, setBatchScoring, { scoreNext }, refreshBundle, jest.fn(), showToast);

  const scoring = drainScoreQueue('insurance-decision', [
    { name: 'Employer coverage' },
    { name: 'Self pay' },
  ]);
  expect(setBatchScoring).toHaveBeenLastCalledWith('Scoring Employer coverage (1 of 2)…');

  await scoring;

  expect(setBatchScoring.mock.calls.flat()).toEqual([
    'Scoring Employer coverage (1 of 2)…',
    'Loading the scorecard for Employer coverage…',
    'Scoring Self pay (2 of 2)…',
    'Refreshing scoring results…',
    null,
  ]);
  expect(scoreNext.mock.calls).toEqual([
    ['insurance-decision', 'Employer coverage'],
    ['insurance-decision', 'Self pay'],
  ]);
  expect(refreshBundle.mock.invocationCallOrder[0]).toBeLessThan(scoreNext.mock.invocationCallOrder[1]);
  expect(refreshBundle).toHaveBeenCalledWith('insurance-decision');
  expect(showToast).toHaveBeenCalledWith('1 option scored. 1 still needs Retry.', 'warning');
  expect(scoreDrainingRef.current).toBe(false);
});

test('a recovered rubric appears before the asking reply, once on stream completion', () => {
  const start = chat.indexOf('const appendArtifactMessagesFromPayload =');
  const end = chat.indexOf('\n  const setStreamingAssistantError', start);
  const reply = { id: 'reply', text: 'Please approve the proposed rubric.' };
  let messages = [reply];
  const rubric = {
    type: 'rubric',
    data: { version: 'rubric-version', status: 'proposed', criteria: [{ label: 'Cost' }] },
  };
  const payload = { artifact_messages: [{ artifact: rubric, before_reply: true }] };
  const append = new Function(
    'useCallback', 'appliedArtifactPayloadsRef', 'toUiMessages', 'setMessages',
    `${chat.slice(start, end)}\nreturn appendArtifactMessagesFromPayload;`,
  )(
    (callback) => callback,
    { current: new WeakSet() },
    (entries) => entries.map((entry) => ({ artifact: entry.artifact, beforeReply: entry.before_reply })),
    (update) => { messages = update(messages); },
  );

  append(payload, reply.id);
  append(payload, reply.id);

  expect(messages).toEqual([{ artifact: rubric, beforeReply: true }, reply]);
});

test('chat approval replaces the original rubric card without appending another table', () => {
  const start = chat.indexOf('const appendArtifactMessagesFromPayload =');
  const end = chat.indexOf('\n  const setStreamingAssistantError', start);
  const helperStart = chat.indexOf('function replaceRubricCard(');
  const helperEnd = chat.indexOf('function toUiMessages(', helperStart);
  const proposed = { type: 'rubric', data: { version: 'v1', status: 'proposed' } };
  const approved = { type: 'rubric', data: { version: 'v1', status: 'approved' } };
  const original = { id: 'original', artifact: proposed };
  const reply = { id: 'reply', text: 'Ready.' };
  let messages = [original, reply];
  const append = new Function(
    'useCallback', 'appliedArtifactPayloadsRef', 'toUiMessages', 'setMessages',
    `${chat.slice(helperStart, helperEnd)}\n${chat.slice(start, end)}\nreturn appendArtifactMessagesFromPayload;`,
  )(
    (callback) => callback, { current: new WeakSet() },
    (entries) => entries.map((entry) => ({ artifact: entry.artifact, replaceExisting: entry.replace_existing })),
    (update) => { messages = update(messages); },
  );
  append({ artifact_messages: [{ artifact: approved, replace_existing: true }] }, reply.id);
  expect(messages).toEqual([{ ...original, artifact: approved }, reply]);
});

test('a rubric the user asks to see again is shown even when the same card is already in the chat', () => {
  const start = chat.indexOf('const appendArtifactMessagesFromPayload =');
  const end = chat.indexOf('\n  const setStreamingAssistantError', start);
  const approved = { type: 'rubric', data: { version: 'v1', status: 'approved' } };
  const original = { id: 'original', artifact: approved };
  let messages = [original];
  const append = new Function(
    'useCallback', 'appliedArtifactPayloadsRef', 'toUiMessages', 'setMessages',
    `${chat.slice(start, end)}\nreturn appendArtifactMessagesFromPayload;`,
  )(
    (callback) => callback, { current: new WeakSet() },
    (entries) => entries.map((entry) => ({ artifact: entry.artifact })),
    (update) => { messages = update(messages); },
  );
  const payload = { artifact_messages: [{ artifact: approved }] };
  append(payload, 'reply');
  append(payload, 'reply');
  expect(messages).toEqual([original, { artifact: approved }]);
});
