import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import YouTubeGiveawayPage from './YouTubeGiveawayPage';
import { GiveawayPrivacyPage, GiveawayRulesPage } from './GiveawayPolicies';
import GiveawayVerificationPage from './GiveawayVerificationPage';
import { postGiveaway, useGiveawayStatus } from './giveawayApi';
import { giveawayCampaign, giveawayPath } from './giveawayCampaign';

jest.mock('./giveawayApi', () => ({
  useGiveawayStatus: jest.fn(),
  postGiveaway: jest.fn(),
}));

function renderPage(page) {
  return render(
    <MemoryRouter initialEntries={[giveawayPath]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      {page}
    </MemoryRouter>,
  );
}

beforeEach(() => {
  useGiveawayStatus.mockReset().mockReturnValue({ status: 'COMING_SOON' });
  postGiveaway.mockReset();
});

afterEach(() => {
  window.history.replaceState({}, '', '/');
});

it('keeps the disabled form in the hero before the gift link and accepts no data', () => {
  renderPage(<YouTubeGiveawayPage />);
  const hero = screen.getByRole('region', { name: /500 subscribers/ });
  const entryCard = within(hero).getByRole('region', { name: 'Giveaway entry' });
  const form = within(entryCard).getByRole('form');
  const giftLink = within(hero).getByRole('link', { name: 'Explore the gift' });

  expect(form.compareDocumentPosition(giftLink) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(giftLink).toHaveAttribute('href', '#featured-gift');
  expect(within(hero).getByText('More items to come')).toBeInTheDocument();
  expect(screen.getByText('Gift package details and value will be updated before entries open.')).toBeInTheDocument();
  expect(within(hero).getByRole('heading', { level: 1, name: 'The road to 500 subscribers. A special thank you is on the way.' })).toBeInTheDocument();
  expect(within(hero).getByRole('link', { name: 'Visit our YouTube channel' })).toHaveAttribute('href', 'https://www.youtube.com/@discoverjaspen');
  expect(screen.getByRole('link', { name: 'JASPEN on YouTube' })).toHaveAttribute('href', 'https://www.youtube.com/@discoverjaspen');
  expect(within(entryCard).getByText('Entry dates will be announced after JASPEN reaches 500 YouTube subscribers.')).toBeInTheDocument();
  expect(within(form).getByLabelText('Name')).toBeDisabled();
  expect(within(form).getByLabelText('Email address')).toBeDisabled();
  expect(within(form).getByLabelText('State or jurisdiction of residence')).toBeDisabled();
  const eligibility = within(form).getByRole('checkbox', { name: /18 or older, a legal resident of one of the 50 United States or Washington, D.C./ });
  expect(eligibility).toBeDisabled();
  expect(eligibility).toHaveAccessibleDescription(/employees and officers.*immediate households are ineligible/);
  expect(within(form).getByRole('checkbox', { name: 'I accept the Official Rules.' })).toBeDisabled();
  expect(within(form).getByRole('checkbox', { name: 'I acknowledge the Giveaway Privacy Notice.' })).toBeDisabled();
  expect(within(form).getByRole('button', { name: 'Enter the giveaway' })).toBeDisabled();
  expect(new FormData(form).entries().next().done).toBe(true);
  expect(fireEvent.submit(form)).toBe(false);
  expect(postGiveaway).not.toHaveBeenCalled();
  expect(within(entryCard).getByText(/does not create a JASPEN account or subscribe you to JASPEN marketing/)).toBeInTheDocument();
});

it('shows the closed state and leaves submission disabled', () => {
  useGiveawayStatus.mockReturnValue({ status: 'CLOSED' });
  renderPage(<YouTubeGiveawayPage />);

  expect(screen.getByText('This giveaway is closed.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Enter the giveaway' })).toBeDisabled();
});

it('when open, shows the New York deadline and posts only registration data and approval versions', async () => {
  useGiveawayStatus.mockReturnValue({
    status: 'OPEN', closesAt: '2030-03-15T16:00:00Z', rulesVersion: 'rules-test', privacyVersion: 'privacy-test',
    prizeItems: [{ name: 'Approved gift item', description: 'Synthetic test prize.' }], prizeValueCents: 12345,
  });
  postGiveaway.mockResolvedValue({ message: 'Check your inbox.' });
  renderPage(<YouTubeGiveawayPage />);

  expect(screen.getByText(/March 15, 2030.*12:00 PM ET/)).toBeInTheDocument();
  expect(screen.getByRole('heading', { name: 'Approved gift item' })).toBeInTheDocument();
  expect(screen.getByText('$123.45')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Example Entrant' } });
  fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'example@example.org' } });
  fireEvent.change(screen.getByLabelText('State or jurisdiction of residence'), { target: { value: 'DC' } });
  screen.getAllByRole('checkbox').forEach(checkbox => fireEvent.click(checkbox));
  fireEvent.submit(screen.getByRole('form', { name: 'Giveaway entry form' }));

  expect(await screen.findByText('Check your inbox.')).toBeInTheDocument();
  expect(postGiveaway).toHaveBeenCalledWith('/entries', {
    name: 'Example Entrant', email: 'example@example.org', residence: 'DC',
    ageEligible: true, acceptRules: true, acknowledgePrivacy: true, website: '',
    rulesVersion: 'rules-test', privacyVersion: 'privacy-test',
  });
  fireEvent.click(screen.getByRole('button', { name: 'Resend a verification email' }));
  fireEvent.change(screen.getByLabelText('Email address for verification'), { target: { value: 'example@example.org' } });
  fireEvent.submit(screen.getByRole('form', { name: 'Resend verification email' }));
  expect(await screen.findByText('Check your inbox.')).toBeInTheDocument();
  expect(postGiveaway).toHaveBeenCalledWith('/resend', { email: 'example@example.org' });
});

it('removes a verification token from the address and submits it just once', async () => {
  const token = 't'.repeat(43);
  window.history.replaceState({}, '', `${giveawayPath}/verify#token=${token}`);
  postGiveaway.mockResolvedValue({ message: 'Your giveaway entry is confirmed.' });
  renderPage(<React.StrictMode><GiveawayVerificationPage /></React.StrictMode>);

  expect(await screen.findByText('Your giveaway entry is confirmed.')).toBeInTheDocument();
  expect(window.location.hash).toBe('');
  expect(postGiveaway).toHaveBeenCalledTimes(1);
  expect(postGiveaway).toHaveBeenCalledWith('/verify', { token });
});

it('navigates between the hero, the rules, and the giveaway privacy notice', () => {
  renderPage(
    <Routes>
      <Route path={giveawayPath} element={<YouTubeGiveawayPage />} />
      <Route path={giveawayCampaign.rulesUrl} element={<GiveawayRulesPage />} />
      <Route path={giveawayCampaign.privacyUrl} element={<GiveawayPrivacyPage />} />
    </Routes>,
  );
  fireEvent.click(screen.getByRole('link', { name: 'Official Rules' }));

  expect(screen.getByRole('heading', { level: 1, name: 'Official Rules' })).toBeInTheDocument();
  expect(screen.getByText(/Hillsboro Row LLC/)).toBeInTheDocument();
  expect(screen.getByText(/4030 Wake Forest Road, Ste 349/)).toBeInTheDocument();
  expect(screen.queryByText(/development draft|final approval|pending sponsor confirmation/i)).not.toBeInTheDocument();
  expect(screen.getByText('Gift package details and value will be updated before entries open.')).toBeInTheDocument();
  expect(screen.getByText('No purchase or payment is necessary to enter or win. A purchase will not increase your chances of winning.')).toBeInTheDocument();
  expect(screen.getByText('Entry dates will be announced after JASPEN reaches 500 YouTube subscribers.')).toBeInTheDocument();
  expect(screen.queryByText(/Opening date and time/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Entry and email verification deadline/)).not.toBeInTheDocument();
  expect(screen.getByText(/50 United States and Washington, D.C./)).toBeInTheDocument();
  expect(screen.getByText(/release YouTube from any liability/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'YouTube Community Guidelines' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('link', { name: 'Giveaway Privacy Notice' }));

  expect(screen.getByRole('heading', { level: 1, name: 'Giveaway Privacy Notice' })).toBeInTheDocument();
  expect(screen.getByText(/90 days after entries close/)).toBeInTheDocument();
  expect(screen.getByText(/We encrypt names, email addresses, and winner shipping addresses before storing them/)).toBeInTheDocument();
  expect(screen.getByText(/4030 Wake Forest Road, Ste 349/)).toBeInTheDocument();
  expect(screen.queryByText(/development draft|final approval|will be confirmed before entries open/i)).not.toBeInTheDocument();
  expect(screen.getByText(/only from the selected winner/)).toBeInTheDocument();
  expect(screen.getAllByRole('link', { name: 'giveaways@jaspen.ai' })[0]).toHaveAttribute('href', 'mailto:giveaways@jaspen.ai');
  fireEvent.click(screen.getByRole('link', { name: 'Back to the giveaway' }));

  expect(screen.getByRole('heading', { level: 1, name: /500 subscribers/ })).toBeInTheDocument();
});

it('shows the opening time on the coming-soon card after dates are announced', () => {
  useGiveawayStatus.mockReturnValue({ status: 'COMING_SOON', opensAt: '2030-03-01T17:00:00Z' });
  renderPage(<YouTubeGiveawayPage />);

  expect(screen.getByText(/Entries open March 1, 2030.*12:00 PM ET/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Enter the giveaway' })).toBeDisabled();
});
