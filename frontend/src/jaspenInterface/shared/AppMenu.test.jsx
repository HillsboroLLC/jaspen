import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import AppMenu from './AppMenu';

jest.mock('../../shared/auth/AuthContext', () => ({
  useAuth: () => ({
    user: { id: 'u-1', email: 'member@example.com', name: 'Member' },
    logout: jest.fn(),
    updateDisplayName: jest.fn(),
    updateUiPreferences: jest.fn(),
    isPlatformAdmin: false,
    isEnterpriseAdmin: false,
    canManageOrg: false,
    isOrgCreator: false,
  }),
}));
jest.mock('../Account/StripeCheckout', () => function MockStripeCheckout() { return null; });
jest.mock('../Workspace/components/SidebarIdentityFooter', () => function MockFooter() { return null; });

function Where() {
  return <div data-testid="where">{useLocation().pathname}</div>;
}

beforeEach(() => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ plans: {}, plan_key: 'free' }) });
});
afterEach(() => { delete global.fetch; });

// P7 (OD-5 A): Projects, Scores and Insights are reachable from the menu; the rest stay "Coming soon".
it.each([['Projects', '/projects'], ['Scores', '/scores'], ['Insights', '/insights']])(
  'opens %s from the menu',
  async (label, path) => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/new']}>
        <AppMenu />
        <Routes><Route path="*" element={<Where />} /></Routes>
      </MemoryRouter>,
    );
    await user.click(screen.getByRole('button', { name: 'Open menu' }));
    const item = screen.getByRole('button', { name: label });
    expect(item).toBeEnabled();
    expect(item).not.toHaveTextContent('Coming soon');
    await user.click(item);
    expect(screen.getByTestId('where')).toHaveTextContent(path);
  },
);

it('keeps the pages outside P7 disabled', async () => {
  const user = userEvent.setup();
  render(<MemoryRouter initialEntries={['/new']}><AppMenu /></MemoryRouter>);
  await user.click(screen.getByRole('button', { name: 'Open menu' }));
  for (const label of ['Dashboard', 'Reports', 'Activity']) {
    expect(screen.getByRole('button', { name: new RegExp(`^${label}`) })).toBeDisabled();
  }
});
