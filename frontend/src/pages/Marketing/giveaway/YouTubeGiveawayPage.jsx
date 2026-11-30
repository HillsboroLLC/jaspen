import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowDown, CalendarDays, Package, PenLine, Milk } from 'lucide-react';
import Seo from '../../../shared/components/Seo';
import { giveawayCampaign, giveawayPath } from './giveawayCampaign';
import '../MarketingPages.css';
import './YouTubeGiveawayPage.css';

const prizeIcons = { bottle: Milk, calendar: CalendarDays, pen: PenLine, box: Package };

const entryStatus = {
  'coming-soon': {
    label: 'Coming soon',
    detail: 'Entries aren’t open yet.',
  },
  active: {
    label: 'Open for entries',
    detail: 'Enter below for a chance to win.',
  },
  closed: {
    label: 'Closed',
    detail: 'This giveaway is closed.',
  },
};

function PolicyLink({ href, children }) {
  return href ? <a href={href}>{children}</a> : <span>{children} to be announced</span>;
}

export function YouTubeGiveaway({ campaign, EntryForm }) {
  const canEnter = Boolean(
    campaign.status === 'active' && campaign.showEntryForm && EntryForm
    && campaign.entryDates && campaign.eligibility && campaign.rulesUrl && campaign.privacyUrl,
  );
  const status = campaign.status === 'closed' || canEnter ? campaign.status : 'coming-soon';
  const { label, detail } = entryStatus[status];
  const { giftImage } = campaign;
  const milestone = new Intl.NumberFormat('en-US').format(campaign.milestone);
  const title = `${milestone}-subscriber ${campaign.name}`;

  return (
    <div className="youtube-giveaway">
      <Seo
        title={title}
        description={campaign.description}
        canonicalPath={giveawayPath}
        noindex={status === 'coming-soon'}
      />
      <header className="giveaway-header">
        <div className="marketing-container giveaway-header-inner">
          <Link to="/" className="giveaway-brand" aria-label="Jaspen home">JASPEN</Link>
          <span className="giveaway-header-label">{campaign.name}</span>
        </div>
      </header>

      <main className="marketing-container giveaway-main">
        <section className="giveaway-hero" aria-labelledby="giveaway-title">
          <div className="giveaway-hero-copy">
            <h1 id="giveaway-title">
              <span className="giveaway-milestone">{milestone} subscribers</span>{' '}
              <span className="giveaway-thanks">Thank you.</span>
            </h1>
            <p>{campaign.description}</p>
            <a className="giveaway-button" href={canEnter ? '#giveaway-entry' : '#featured-gift'}>
              {canEnter ? 'Enter the giveaway' : 'Explore the gift'}
              <ArrowDown aria-hidden="true" size={16} />
            </a>
          </div>

          <figure className="giveaway-figure">
            <div className="giveaway-photo">
              <img src={giftImage.src} alt={giftImage.alt} width={giftImage.width} height={giftImage.height} />
            </div>
            <figcaption>
              {campaign.prizesConfirmed ? 'Featured gift' : 'Proposed gift'}
              <span aria-hidden="true">/</span>
              {giftImage.caption}
            </figcaption>
          </figure>
        </section>

        <section className="giveaway-gift" aria-labelledby="featured-gift">
          <div className="giveaway-section-heading">
            <h2 id="featured-gift" tabIndex={-1}>Inside the gift box</h2>
            {!campaign.prizesConfirmed && <p>Proposed items. Final selection to be confirmed.</p>}
          </div>
          <ul className="giveaway-prizes">
            {campaign.prizes.map(({ name, description, icon }) => {
              const Icon = prizeIcons[icon] || Package;
              return (
                <li key={name}>
                  <Icon size={20} strokeWidth={1.7} aria-hidden="true" />
                  <h3>{name}</h3>
                  <p>{description}</p>
                </li>
              );
            })}
          </ul>
          <p className="giveaway-value">
            Approximate retail value <strong>{campaign.retailValue ?? 'To be confirmed'}</strong>
          </p>
        </section>

        <section className="giveaway-registration" aria-labelledby="giveaway-entry">
          <div className="giveaway-entry-summary">
            <span className="giveaway-status">{label}</span>
            <h2 id="giveaway-entry" tabIndex={-1}>Giveaway entry</h2>
            <p>{detail}</p>
            <p>Free to enter. No purchase necessary.</p>
          </div>
          <div className="giveaway-entry-details">
            <p>Entry dates: {campaign.entryDates ?? 'To be announced'}</p>
            <p>Eligibility: {campaign.eligibility ?? 'To be announced'}</p>
            {canEnter && <EntryForm campaign={campaign} />}
            <p>Entering this giveaway does not create a JASPEN account or subscribe you to JASPEN marketing communications.</p>
            <ul className="giveaway-policies">
              <li><PolicyLink href={campaign.rulesUrl}>Official rules</PolicyLink></li>
              <li><PolicyLink href={campaign.privacyUrl}>Giveaway privacy notice</PolicyLink></li>
            </ul>
          </div>
        </section>
      </main>

      <footer className="giveaway-footer">
        <div className="marketing-container giveaway-footer-inner">
          <Link to="/" className="giveaway-brand" aria-label="Jaspen home">JASPEN</Link>
          <p>© {new Date().getFullYear()} Jaspen. All rights reserved.</p>
        </div>
      </footer>
    </div>
  );
}

export default function YouTubeGiveawayPage() {
  return <YouTubeGiveaway campaign={giveawayCampaign} />;
}
