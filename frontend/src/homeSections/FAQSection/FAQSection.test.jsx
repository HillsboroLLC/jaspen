import React from 'react';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import FAQSection from './FAQSection';
import { resetFreePlanCredits } from '../../shared/billing/freePlanCredits';

function catalogWithFree(credits) {
  return jest.fn().mockResolvedValue({ ok: true, json: async () => ({ plans: { free: { monthly_credits: credits } } }) });
}

beforeEach(() => {
  resetFreePlanCredits();
  global.fetch = catalogWithFree(500);
});

afterEach(() => {
  delete global.fetch;
});

describe('FAQSection Thinking Power copy', () => {
  it('explains plan ranges, shared allowances, and variability', async () => {
    const user = userEvent.setup();
    render(<FAQSection />);

    await user.click(screen.getByRole('button', { name: /what is a credit/i }));
    const answer = screen.getByText(/Team 29,000 shared supports/);
    await waitFor(() => expect(answer).toHaveTextContent(/Free 500 supports ~1–2 evaluations/));
    expect(screen.getByText(/Team 29,000 shared supports ~165–230 evaluations/)).toBeInTheDocument();
    expect(screen.getByText(/Business 80,000 shared supports ~455–640 evaluations/)).toBeInTheDocument();
    expect(screen.getByText(/These ranges are approximate, not guaranteed/)).toHaveTextContent(/attachments, analysis depth, revisions, and follow-up/);
  });

  it('grounds the Free estimate in representative workflow testing', async () => {
    const user = userEvent.setup();
    render(<FAQSection />);

    await user.click(screen.getByRole('button', { name: /free plan just a trial/i }));
    expect(screen.getByText(/representative workflow testing, that supports approximately 1–2 evaluations/i)).toBeInTheDocument();
  });

  it('explains automatic routing without asking customers to choose horsepower', async () => {
    const user = userEvent.setup();
    render(<FAQSection />);

    await user.click(screen.getByRole('button', { name: /how does jaspen choose the right ai model/i }));
    expect(screen.getByText(/you do not need to choose one/i)).toBeInTheDocument();
    expect(screen.getByText(/automatically selects the appropriate reasoning depth/i)).toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/Pluto|Orbit|Titan/);
  });

  it('shows no figure in the answer until the catalog answers', async () => {
    resetFreePlanCredits();
    global.fetch = jest.fn(() => new Promise(() => {}));
    const user = userEvent.setup();
    render(<FAQSection />);

    await user.click(screen.getByRole('button', { name: /free plan just a trial/i }));
    const answer = screen.getByText(/Free is a real plan with/);
    expect(answer).toHaveTextContent(/Free is a real plan with credits every month/);
    expect(within(answer).getByTestId('credits-pending')).toBeInTheDocument();
  });

  it('states the Free allowance the billing catalog reports for this environment', async () => {
    resetFreePlanCredits();
    global.fetch = catalogWithFree(300);
    const user = userEvent.setup();
    render(<FAQSection />);

    await user.click(screen.getByRole('button', { name: /free plan just a trial/i }));
    const answer = screen.getByText(/Free is a real plan with/);
    await waitFor(() => expect(answer).toHaveTextContent(/Free is a real plan with 300 credits every month/));
    expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining('/api/v1/billing/catalog'), expect.anything());
  });
});
