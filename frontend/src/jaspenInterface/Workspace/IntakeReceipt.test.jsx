import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import IntakeReceipt from './IntakeReceipt';
import { jasApi } from '../../services/jaspenApi';

jest.mock('../../services/jaspenApi', () => ({
  jasApi: { getDecisionBaseline: jest.fn() },
}));

function baseline(structure, sealed = false) {
  return {
    baseline: {
      sealed,
      submission_payload: {
        turns: [{ role: 'user', content: 'We could lease, buy, or repair. The existing equipment is aging.' }],
        structure,
      },
    },
  };
}

it('keeps the correction window available without counting unworked intake fields as zero', async () => {
  jasApi.getDecisionBaseline.mockResolvedValue(baseline({}));
  render(<IntakeReceipt threadId="decision" />);
  await screen.findByRole('heading', { name: /what Jaspen received/i });
  expect(screen.queryAllByText('0')).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Correct or add to this' }));
  fireEvent.change(screen.getByLabelText(/Options under consideration/), {
    target: { value: 'Lease\nBuy\nRepair' },
  });
  expect(screen.getByText('options').closest('li')).toHaveTextContent(/^3\s*options$/);
  expect(screen.queryAllByText('0')).toHaveLength(0);
});

it('counts saved draft entries and leaves unworked fields uncounted', async () => {
  jasApi.getDecisionBaseline.mockResolvedValue(baseline({
    alternatives: ['Lease', 'Buy', 'Repair'],
    criteria: [{ label: 'Cost' }],
    assumptions: ['Equipment lasts another year'],
    risks: [],
    dependencies: [],
    sources: [],
    confirmed: false,
  }));
  render(<IntakeReceipt threadId="decision" />);
  const receipt = await screen.findByRole('region', { name: /what Jaspen received/i });
  expect(within(receipt).getByText('options').closest('li')).toHaveTextContent(/^3\s*options$/);
  expect(within(receipt).getByText('decision criterion').closest('li')).toHaveTextContent(/^1\s*decision criterion$/);
  expect(within(receipt).getByText('stated assumption').closest('li')).toHaveTextContent(/^1\s*stated assumption$/);
  expect(within(receipt).queryAllByText('0')).toHaveLength(0);
});

it('preserves a zero that was explicitly confirmed and closes the receipt once sealed', async () => {
  jasApi.getDecisionBaseline.mockResolvedValue(baseline({
    alternatives: ['Lease'],
    criteria: [],
    assumptions: [],
    risks: [],
    dependencies: [],
    sources: [],
    confirmed: true,
  }));
  const { rerender } = render(<IntakeReceipt threadId="decision" />);
  await screen.findByRole('heading', { name: /what Jaspen received/i });
  expect(screen.getByText('decision criteria').closest('li')).toHaveTextContent(/^0\s*decision criteria$/);

  jasApi.getDecisionBaseline.mockResolvedValue(baseline({}, true));
  await act(async () => {
    rerender(<IntakeReceipt threadId="sealed-decision" />);
  });
  expect(screen.queryByRole('heading', { name: /what Jaspen received/i })).not.toBeInTheDocument();
  rerender(<IntakeReceipt threadId="sealed-decision" analysisStarted />);
  expect(screen.queryByRole('heading', { name: /what Jaspen received/i })).not.toBeInTheDocument();
});
