import React from 'react';
import { render, renderHook, screen, waitFor } from '@testing-library/react';
import { readAccountLimit, resetFreePlanCredits, useFreePlanCredits } from './freePlanCredits';
import CreditsFigure from './CreditsFigure';

function catalogWithFree(credits) {
  return jest.fn().mockResolvedValue({ ok: true, json: async () => ({ plans: { free: { monthly_credits: credits } } }) });
}

beforeEach(() => resetFreePlanCredits());
afterEach(() => { delete global.fetch; });

it('has no figure until the catalog answers, then reports what it offers new Free accounts', async () => {
  global.fetch = catalogWithFree(500);
  const { result } = renderHook(() => useFreePlanCredits());
  expect(result.current).toBeNull();
  await waitFor(() => expect(result.current).toBe(500));
});

it("prefers the member's own allowance from the first render: an existing account keeps what it receives", async () => {
  global.fetch = catalogWithFree(500);
  const seen = [];
  renderHook(() => { seen.push(useFreePlanCredits(300)); });
  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  expect(new Set(seen)).toEqual(new Set([300]));
});

it('stays without a figure when the catalog cannot be read', async () => {
  global.fetch = jest.fn().mockRejectedValue(new Error('offline'));
  const { result } = renderHook(() => useFreePlanCredits());
  await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
  expect(result.current).toBeNull();
});

it('reads the catalog once for every display on the page', async () => {
  global.fetch = catalogWithFree(500);
  const { result: first } = renderHook(() => useFreePlanCredits());
  const { result: second } = renderHook(() => useFreePlanCredits());
  await waitFor(() => expect(first.current).toBe(500));
  await waitFor(() => expect(second.current).toBe(500));
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

it('renders a placeholder, not a number, while the allowance is unknown', () => {
  const { rerender } = render(<p>Free <CreditsFigure value={null} /> credits</p>);
  expect(screen.getByTestId('credits-pending')).toHaveAttribute('aria-hidden', 'true');
  expect(screen.getByText(/Free/)).toHaveTextContent(/^Free credits$/);
  rerender(<p>Free <CreditsFigure value={1500} /> credits</p>);
  expect(screen.queryByTestId('credits-pending')).toBeNull();
  expect(screen.getByText(/Free/)).toHaveTextContent('Free 1,500 credits');
});

describe('an account-specific allowance', () => {
  it('keeps an explicit zero: the account receives no monthly credits, not the catalog figure', async () => {
    global.fetch = catalogWithFree(500);
    const seen = [];
    renderHook(() => { seen.push(useFreePlanCredits(0)); });
    await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
    expect(new Set(seen)).toEqual(new Set([0]));
  });

  it('keeps a zero reported as text', () => {
    global.fetch = catalogWithFree(500);
    const { result } = renderHook(() => useFreePlanCredits('0'));
    expect(result.current).toBe(0);
  });

  it('uses a positive allowance as given', () => {
    global.fetch = catalogWithFree(500);
    const { result } = renderHook(() => useFreePlanCredits(1200));
    expect(result.current).toBe(1200);
  });

  it.each([
    ['undefined (billing status not loaded)', undefined],
    ['null (no allowance reported)', null],
    ['an empty string', ''],
    ['non-numeric text', 'unlimited'],
    ['a negative number', -5],
    ['a boolean', true],
  ])('falls back to the catalog when the account value is %s', async (_label, value) => {
    global.fetch = catalogWithFree(500);
    const { result } = renderHook(() => useFreePlanCredits(value));
    expect(result.current).toBeNull();
    await waitFor(() => expect(result.current).toBe(500));
  });

  it('shows nothing (placeholder) when the account value is missing and the catalog cannot be read', async () => {
    global.fetch = jest.fn().mockRejectedValue(new Error('offline'));
    const { result } = renderHook(() => useFreePlanCredits(undefined));
    await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(1));
    expect(result.current).toBeNull();
  });

  it('renders zero as the figure 0, not as the placeholder', () => {
    render(<p>Free <CreditsFigure value={0} /> credits</p>);
    expect(screen.queryByTestId('credits-pending')).toBeNull();
    expect(screen.getByText(/Free/)).toHaveTextContent('Free 0 credits');
  });
});

describe('readAccountLimit', () => {
  it.each([
    [0, 0], ['0', 0], [300, 300], ['1500', 1500],
    [undefined, null], [null, null], ['', null], ['  ', null], ['n/a', null], [-1, null], [Number.NaN, null], [false, null],
  ])('reads %p as %p', (input, expected) => {
    expect(readAccountLimit(input)).toBe(expected);
  });
});
