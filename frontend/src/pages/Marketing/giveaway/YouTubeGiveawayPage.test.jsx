import React from 'react';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import YouTubeGiveawayPage, { YouTubeGiveaway } from './YouTubeGiveawayPage';
import { giveawayCampaign } from './giveawayCampaign';

function renderPage(page) {
  return render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      {page}
    </MemoryRouter>,
  );
}

const activeCampaign = {
  ...giveawayCampaign,
  status: 'active',
  showEntryForm: true,
  entryDates: 'Entry dates for this test',
  eligibility: 'Eligibility for this test',
  rulesUrl: '/test-rules',
  privacyUrl: '/test-privacy',
};

function ExampleEntryForm() {
  return <form aria-label="Test giveaway entry"><input type="email" aria-label="Email" /></form>;
}

it('shows the proposed gift and entry disclosures without collecting personal information', () => {
  renderPage(<YouTubeGiveawayPage />);

  expect(screen.getByRole('heading', { level: 1, name: /500 subscribers/ })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Explore the gift' })).toHaveAttribute('href', '#featured-gift');
  expect(screen.getByText('Coming soon')).toBeInTheDocument();
  expect(screen.getByText('Free to enter. No purchase necessary.')).toBeInTheDocument();
  expect(screen.getByText(/does not create a JASPEN account or subscribe you/)).toBeInTheDocument();
  expect(screen.getByText('Official rules to be announced')).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Enter the giveaway' })).not.toBeInTheDocument();
  expect(document.querySelector('meta[name="robots"]')).toHaveAttribute('content', 'noindex, nofollow');
});

it.each([
  { status: 'closed' },
  { showEntryForm: false },
  { privacyUrl: null },
  { rulesUrl: null },
  { entryDates: null },
  { eligibility: null },
])('keeps configured registration unavailable with %j', (overrides) => {
  renderPage(<YouTubeGiveaway campaign={{ ...activeCampaign, ...overrides }} EntryForm={ExampleEntryForm} />);

  expect(screen.getByText(overrides.status === 'closed' ? 'This giveaway is closed.' : 'Entries aren’t open yet.')).toBeInTheDocument();
  expect(screen.queryByRole('form')).not.toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'Enter the giveaway' })).not.toBeInTheDocument();
});

it('keeps registration unavailable until an entry form is supplied', () => {
  renderPage(<YouTubeGiveaway campaign={activeCampaign} />);

  expect(screen.getByText('Entries aren’t open yet.')).toBeInTheDocument();
  expect(screen.queryByRole('form')).not.toBeInTheDocument();
});

it('places the configured future form and policy links in the entry section', () => {
  renderPage(<YouTubeGiveaway campaign={activeCampaign} EntryForm={ExampleEntryForm} />);

  expect(screen.getByText('Open for entries')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Enter the giveaway' })).toHaveAttribute('href', '#giveaway-entry');
  expect(screen.getByRole('link', { name: 'Official rules' })).toHaveAttribute('href', '/test-rules');
  expect(screen.getByRole('link', { name: 'Giveaway privacy notice' })).toHaveAttribute('href', '/test-privacy');
  expect(screen.getByRole('region', { name: 'Giveaway entry' })).toContainElement(
    screen.getByRole('form', { name: 'Test giveaway entry' }),
  );
});
