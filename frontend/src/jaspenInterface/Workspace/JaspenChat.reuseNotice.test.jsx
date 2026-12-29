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

test('Score fresh shows it is unavailable while scoring runs', () => {
  const onScoreFresh = jest.fn();
  render(<ScoreReuseNotice provenance={{ root_scorecard_id: 'card' }} onScoreFresh={onScoreFresh} scoringNow />);
  const button = screen.getByRole('button', { name: 'Score fresh' });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(onScoreFresh).not.toHaveBeenCalled();
});

test.each([['succeeds', { ok: true }], ['fails', { ok: false }]])(
  'a double click sends one request, and options queued meanwhile are picked up when it %s', async (_name, outcome) => {
    const chat = require('fs').readFileSync(require('path').join(__dirname, 'JaspenChat.jsx'), 'utf8');
    const start = chat.indexOf('const handleScoreFresh = async');
    const body = chat.slice(start, chat.indexOf('const refreshThreadWbs', start));
    let finish;
    const Jaspen = { scoreFresh: jest.fn(() => new Promise((resolve) => { finish = resolve; })) };
    const scoreDrainingRef = { current: false };
    const setBatchScoring = jest.fn();
    // refreshBundle drains the queue only when nothing else is scoring.
    const freeAtRefresh = [];
    const refreshBundle = jest.fn(async () => { freeAtRefresh.push(!scoreDrainingRef.current); });
    const scoreFresh = new Function(
      'sessionId', 'currentSessionId', 'scoreDrainingRef', 'setBatchScoring', 'Jaspen', 'refreshBundle', 'showToast',
      `${body}\nreturn handleScoreFresh;`,
    )('thread', null, scoreDrainingRef, setBatchScoring, Jaspen, refreshBundle, jest.fn());
    const first = scoreFresh({ scorecardId: 'card' });
    expect(setBatchScoring).toHaveBeenLastCalledWith(expect.any(String));
    await scoreFresh({ scorecardId: 'card' });
    expect(Jaspen.scoreFresh).toHaveBeenCalledTimes(1);
    finish(outcome);
    await first;
    expect(setBatchScoring).toHaveBeenLastCalledWith(null);
    expect(freeAtRefresh).toEqual([true]);
  },
);

test('both places that show scorecards tell the button when scoring runs', () => {
  const chat = require('fs').readFileSync(require('path').join(__dirname, 'JaspenChat.jsx'), 'utf8');
  expect(chat.match(/onScoreFresh: handleScoreFresh,\s+scoringNow: Boolean\(batchScoring\),/g)).toHaveLength(2);
});
