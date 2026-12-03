import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import Walkthrough from './Walkthrough';
import { markFeatureSeen } from './guidedDecisionState';

describe('Walkthrough composer ownership', () => {
  const NativeMutationObserver = global.MutationObserver;

  beforeEach(() => {
    jest.useFakeTimers();
    localStorage.clear();
    Object.defineProperty(HTMLElement.prototype, 'offsetParent', {
      configurable: true,
      get() { return document.body; },
    });
    jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      top: 100, left: 100, right: 500, bottom: 180, width: 400, height: 80,
    });
    global.MutationObserver = class {
      observe() {}
      disconnect() {}
    };
  });

  afterEach(() => {
    jest.runOnlyPendingTimers();
    jest.useRealTimers();
    jest.restoreAllMocks();
    global.MutationObserver = NativeMutationObserver;
    document.body.innerHTML = '';
  });

  test('typing dismisses the Add context tip without consuming the message', () => {
    const user = { id: 'coach-user' };
    markFeatureSeen(user, 'chat');
    markFeatureSeen(user, 'objective');
    document.body.innerHTML = `
      <form class="jas-chat-input-area"><input aria-label="Decision message" /></form>
      <div class="jas-connector-context-tags">Jira</div>
    `;
    const input = screen.getByLabelText('Decision message');
    const host = document.createElement('div');
    document.body.appendChild(host);
    render(<Walkthrough user={user} />, { container: host });

    act(() => { jest.advanceTimersByTime(750); });
    const tipTitle = screen.getByText('Add context.');
    expect(tipTitle).toBeInTheDocument();
    expect(tipTitle.closest('div')).toHaveStyle({ pointerEvents: 'none' });
    expect(screen.getByRole('button', { name: 'Got it' })).toHaveStyle({ pointerEvents: 'auto' });

    fireEvent.input(input, { target: { value: 'Score this now' } });
    expect(input).toHaveValue('Score this now');
    expect(screen.queryByText('Add context.')).not.toBeInTheDocument();
  });
  test('AI toolbar tip highlights the whole toolbar and keeps Dismiss / Got it', () => {
    const user = { id: 'toolbar-user' };
    markFeatureSeen(user, 'chat');
    markFeatureSeen(user, 'objective');
    markFeatureSeen(user, 'dataContext');
    document.body.innerHTML = `
      <div class="jas-ai-toolbar">
        <button class="gd-nav-icon" aria-label="Brainstorm with ChatGPT"></button>
        <button class="gd-nav-icon" aria-label="Open Guided Decision"></button>
      </div>
    `;
    const toolbar = document.querySelector('.jas-ai-toolbar');
    const host = document.createElement('div');
    document.body.appendChild(host);
    render(<Walkthrough user={user} />, { container: host });

    act(() => { jest.advanceTimersByTime(750); });
    expect(screen.getByText('Explore ideas with AI')).toBeInTheDocument();
    expect(screen.getByText(/Use Guided Decision to organize your thoughts/)).toBeInTheDocument();
    expect(screen.getByText(/bring your discoveries back into JASPEN\./)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Dismiss' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Got it' })).toBeInTheDocument();
    // Ring wraps the toolbar's rect (100,100)-(500,180) plus padding.
    expect(document.querySelector('.gd-coach-ring')).toHaveStyle({ top: '94px', left: '94px', width: '412px', height: '92px' });

    // Clicking any toolbar icon counts as discovering it and closes the tip.
    fireEvent.click(screen.getByRole('button', { name: 'Brainstorm with ChatGPT' }));
    expect(screen.queryByText('Explore ideas with AI')).not.toBeInTheDocument();
    expect(toolbar).toBeInTheDocument();
  });
});
