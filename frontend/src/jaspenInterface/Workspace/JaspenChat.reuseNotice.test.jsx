import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import ScoreReuseNotice from './ScoreReuseNotice';

test('reused scorecard identifies provenance, free reuse, and offers fresh scoring', () => {
  const onScoreFresh = jest.fn();
  render(<ScoreReuseNotice
    provenance={{
      source_user_name: 'Avery',
      source_created_at: '2026-10-16T12:00:00Z',
      root_scorecard_id: 'original-card',
    }}
    scorecardId="reused-card"
    optionKey="option-b"
    onScoreFresh={onScoreFresh}
  />);

  expect(screen.getByText(/Reused Avery’s judgment/)).toBeInTheDocument();
  expect(screen.getByText(/No Thinking Power was charged/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Score fresh' }));
  expect(onScoreFresh).toHaveBeenCalledWith({
    scorecardId: 'reused-card',
    optionKey: 'option-b',
  });
});

test('a double click on Score fresh sends one scoring request', async () => {
  const chat = require('fs').readFileSync(require('path').join(__dirname, 'JaspenChat.jsx'), 'utf8');
  const start = chat.indexOf('const handleScoreFresh = async');
  const body = chat.slice(start, chat.indexOf('const refreshThreadWbs', start));
  let finish;
  const Jaspen = { scoreFresh: jest.fn(() => new Promise((resolve) => { finish = resolve; })) };
  const scoreDrainingRef = { current: false };
  const scoreFresh = new Function(
    'sessionId', 'currentSessionId', 'scoreDrainingRef', 'Jaspen', 'refreshBundle', 'showToast',
    `${body}\nreturn handleScoreFresh;`,
  )('thread', null, scoreDrainingRef, Jaspen, jest.fn(), jest.fn());
  const first = scoreFresh({ scorecardId: 'card' });
  await scoreFresh({ scorecardId: 'card' });
  expect(Jaspen.scoreFresh).toHaveBeenCalledTimes(1);
  finish({ ok: true });
  await first;
  expect(scoreDrainingRef.current).toBe(false);
});
