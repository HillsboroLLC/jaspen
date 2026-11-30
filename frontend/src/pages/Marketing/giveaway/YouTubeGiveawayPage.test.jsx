import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import YouTubeGiveawayPage, { YouTubeGiveaway } from './YouTubeGiveawayPage';
import { GiveawayPrivacyPage, GiveawayRulesPage } from './GiveawayPolicies';
import { getEntryStatus, giveawayCampaign, giveawayPath, GIVEAWAY_STATUS } from './giveawayCampaign';

const { COMING_SOON, ACTIVE, CLOSED } = GIVEAWAY_STATUS;

function renderPage(page, path = giveawayPath) {
  return render(
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      {page}
    </MemoryRouter>,
  );
}

const scheduledCampaign = {
  ...giveawayCampaign,
  status: ACTIVE,
  opensAt: '2030-01-01T12:00:00Z',
  closesAt: '2030-01-15T12:00:00Z',
  datesApproved: true,
  rulesApproved: true,
  privacyApproved: true,
  entrySystemTested: true,
};

it('shows a disabled entry form in the hero before the link to the gift', () => {
  renderPage(<YouTubeGiveawayPage />);

  const hero = screen.getByRole('region', { name: /500 subscribers/ });
  const entryCard = within(hero).getByRole('region', { name: 'Giveaway entry' });
  const form = within(entryCard).getByRole('form');
  const giftLink = within(hero).getByRole('link', { name: 'Explore the gift' });

  expect(form.compareDocumentPosition(giftLink) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(giftLink).toHaveAttribute('href', '#featured-gift');
  expect(within(entryCard).getByText('Coming soon')).toBeInTheDocument();
  expect(within(entryCard).getByText('Entries open when JASPEN reaches 500 subscribers.')).toBeInTheDocument();
  expect(within(form).getByLabelText('Name')).toBeDisabled();
  expect(within(form).getByLabelText('Email address')).toBeDisabled();
  expect(within(form).getByRole('button', { name: 'Enter the giveaway' })).toBeDisabled();
  expect(new FormData(form).entries().next().done).toBe(true);
  expect(fireEvent.submit(form)).toBe(false);
  expect(within(entryCard).getByText('Free to enter. No purchase necessary.')).toBeInTheDocument();
  expect(within(entryCard).getByText(/does not create a JASPEN account or sign you up for marketing/)).toBeInTheDocument();
  expect(within(entryCard).getByText(/We'll request shipping information only if you're selected as a winner\./)).toBeInTheDocument();
  expect(within(entryCard).getByRole('link', { name: 'Official Rules' })).toHaveAttribute('href', giveawayCampaign.rulesUrl);
  expect(within(entryCard).getByRole('link', { name: 'Giveaway Privacy Notice' })).toHaveAttribute('href', giveawayCampaign.privacyUrl);
  expect(document.querySelector('meta[name="robots"]')).toHaveAttribute('content', 'noindex, nofollow');
});

it.each([
  { status: COMING_SOON },
  { datesApproved: false },
  { rulesApproved: false },
  { privacyApproved: false },
  { entrySystemTested: false },
  { rulesUrl: null },
  { privacyUrl: null },
  { opensAt: null },
  { closesAt: 'invalid' },
  { closesAt: scheduledCampaign.opensAt },
  { eligibility: null },
])('keeps registration unavailable when %j', (overrides) => {
  const now = Date.parse('2030-01-07T12:00:00Z');
  expect(getEntryStatus({ ...scheduledCampaign, ...overrides }, true, now)).toBe(COMING_SOON);
});

it('requires the approved entry window and an implemented form', () => {
  const opening = Date.parse(scheduledCampaign.opensAt);
  const closing = Date.parse(scheduledCampaign.closesAt);

  expect(getEntryStatus(scheduledCampaign, false, opening)).toBe(COMING_SOON);
  expect(getEntryStatus(scheduledCampaign, true, opening - 1)).toBe(COMING_SOON);
  expect(getEntryStatus(scheduledCampaign, true, opening)).toBe(ACTIVE);
  expect(getEntryStatus(scheduledCampaign, true, closing)).toBe(CLOSED);
  expect(getEntryStatus({ ...scheduledCampaign, status: CLOSED }, true, opening)).toBe(CLOSED);
});

it('shows the disabled form when the giveaway is closed', () => {
  renderPage(<YouTubeGiveaway campaign={{ ...giveawayCampaign, status: CLOSED }} />);

  expect(screen.getByText('This giveaway is closed.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Enter the giveaway' })).toBeDisabled();
});

it('navigates between the hero, the draft rules, and the dedicated privacy notice', () => {
  renderPage(
    <Routes>
      <Route path={giveawayPath} element={<YouTubeGiveawayPage />} />
      <Route path={giveawayCampaign.rulesUrl} element={<GiveawayRulesPage />} />
      <Route path={giveawayCampaign.privacyUrl} element={<GiveawayPrivacyPage />} />
    </Routes>,
  );

  fireEvent.click(screen.getByRole('link', { name: 'Official Rules' }));

  expect(screen.getByRole('heading', { level: 1, name: 'Official Rules' })).toBeInTheDocument();
  expect(screen.getByText(/U\.S\. residents age 18 or older, subject to final legal review/)).toBeInTheDocument();
  expect(screen.getByText(/do not need to subscribe, like, or comment/)).toBeInTheDocument();
  expect(screen.getByText(/release YouTube from any liability/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'YouTube Community Guidelines' })).toHaveAttribute(
    'href', 'https://support.google.com/youtube/answer/9288567',
  );

  fireEvent.click(screen.getByRole('link', { name: 'Giveaway Privacy Notice' }));

  expect(screen.getByRole('heading', { level: 1, name: 'Giveaway Privacy Notice' })).toBeInTheDocument();
  expect(screen.getByText(/marketing use requires appropriate separate consent/)).toBeInTheDocument();
  expect(screen.getByText(/only from selected winners/)).toBeInTheDocument();
  expect(screen.getByText(/retention period, deletion process, and privacy contact/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('link', { name: 'Back to the giveaway' }));

  expect(screen.getByRole('heading', { level: 1, name: /500 subscribers/ })).toBeInTheDocument();
});
