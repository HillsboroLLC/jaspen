const fs = require('fs');
const path = require('path');

const chat = fs.readFileSync(path.join(__dirname, 'JaspenChat.jsx'), 'utf8');
const take = (from, to) => chat.slice(chat.indexOf(from), chat.indexOf(to, chat.indexOf(from)));
const { replaceRubricCard, conversationEndKey } = new Function(
  `${take('function replaceRubricCard(', '// Changes when the conversation')}
   ${take('function conversationEndKey(', 'function toUiMessages(')}
   return { replaceRubricCard, conversationEndKey };`,
)();

const card = (status) => ({ type: 'rubric', data: { version: 'v1', status } });

test.each([
  ['above a reply', [{ id: 'u', text: 'Hello' }, { artifact: card('proposed') }, { id: 'a', text: 'Does this look right?' }]],
  ['as the newest message', [{ id: 'u', text: 'Hello' }, { artifact: card('proposed') }]],
])('approving criteria %s leaves the page where it is', (_where, before) => {
  const after = replaceRubricCard(before, card('approved'));
  expect(after.some((message) => message.artifact?.data.status === 'approved')).toBe(true);
  expect(conversationEndKey(after)).toBe(conversationEndKey(before));
});

test('a new message, a growing reply and a new card still scroll into view', () => {
  const before = [{ id: 'u', text: 'Hello' }, { id: 'a', text: 'Hi' }];
  const key = conversationEndKey(before);
  expect(conversationEndKey([...before, { id: 'u2', text: 'Next' }])).not.toBe(key);
  expect(conversationEndKey([before[0], { id: 'a', text: 'Hi there' }])).not.toBe(key);
  expect(conversationEndKey([...before, { artifact: card('proposed') }])).not.toBe(key);
});

test('both the page and the side panel follow the end of the conversation, not every update', () => {
  expect(chat).toContain("useEffect(() => { scrollToEnd('smooth'); }, [conversationEnd, busy]);");
  expect(chat).toContain('scenarioDrawerView, conversationEnd, busy, syncAiDrawerToBottom]');
});

test('the side panel stops following content changes once the user scrolls up', () => {
  const observers = [];
  class Observer { constructor(run) { this.run = run; observers.push(this); } observe() {} disconnect() {} }
  const node = document.createElement('div');
  Object.defineProperties(node, { scrollHeight: { value: 1000 }, clientHeight: { value: 300 }, scrollTop: { value: 700, writable: true } });
  node.scrollTo = jest.fn();
  const body = chat.slice(chat.indexOf('const syncAiDrawerToBottom = useCallback('), chat.indexOf('  useLayoutEffect(() => {\n    if (!aiDrawerOpen) return;'));
  const sync = new Function(
    'useCallback', 'aiMessagesRef', 'aiMessagesEndRef', 'ResizeObserver', 'MutationObserver',
    `${body}\nreturn syncAiDrawerToBottom;`,
  )((fn) => fn, { current: node }, { current: { scrollIntoView: jest.fn() } }, Observer, Observer);
  const stop = sync();
  observers.forEach((observer) => observer.run());
  expect(node.scrollTo).toHaveBeenCalledTimes(2);
  node.scrollTop = 200;
  node.dispatchEvent(new Event('scroll'));
  observers.forEach((observer) => observer.run());
  expect(node.scrollTo).toHaveBeenCalledTimes(2);
  stop();
});
