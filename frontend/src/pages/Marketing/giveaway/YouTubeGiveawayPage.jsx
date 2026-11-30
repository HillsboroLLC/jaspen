import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowDown, CalendarDays, Package, PenLine, Milk } from 'lucide-react';
import Seo from '../../../shared/components/Seo';
import GiveawayLayout from './GiveawayLayout';
import { getEntryStatus, giveawayCampaign, giveawayPath, GIVEAWAY_STATUS } from './giveawayCampaign';

const prizeIcons = { bottle: Milk, calendar: CalendarDays, pen: PenLine, box: Package };

const entryStatusLabels = {
  [GIVEAWAY_STATUS.COMING_SOON]: 'Coming soon',
  [GIVEAWAY_STATUS.ACTIVE]: 'Open for entries',
  [GIVEAWAY_STATUS.CLOSED]: 'Closed',
};

function GiveawayEntryCard({ campaign, milestone, status, EntryForm }) {
  const canEnter = status === GIVEAWAY_STATUS.ACTIVE;

  return (
    <section className="giveaway-entry-details" aria-labelledby="giveaway-entry-heading">
      <div className="giveaway-entry-heading">
        <h2 id="giveaway-entry-heading">Giveaway entry</h2>
        <span className="giveaway-status">{entryStatusLabels[status]}</span>
      </div>
      {status === GIVEAWAY_STATUS.COMING_SOON && (
        <p className="giveaway-opening">Entries open when JASPEN reaches {milestone} subscribers.</p>
      )}
      {status === GIVEAWAY_STATUS.CLOSED && <p>This giveaway is closed.</p>}
      {canEnter ? <EntryForm campaign={campaign} /> : (
        <form
          aria-label="Giveaway entry form"
          onSubmit={(event) => event.preventDefault()}
        >
          <fieldset disabled className="giveaway-entry-fields">
            <label>
              Name
              <input type="text" />
            </label>
            <label>
              Email address
              <input type="email" />
            </label>
            <button type="submit">Enter the giveaway</button>
          </fieldset>
        </form>
      )}
      <p>Free to enter. No purchase necessary.</p>
      <p>Entering does not create a JASPEN account or sign you up for marketing. We'll request shipping information only if you're selected as a winner.</p>
      <ul className="giveaway-policies">
        {campaign.rulesUrl && <li><Link to={campaign.rulesUrl}>Official Rules</Link></li>}
        {campaign.privacyUrl && <li><Link to={campaign.privacyUrl}>Giveaway Privacy Notice</Link></li>}
      </ul>
    </section>
  );
}

export function YouTubeGiveaway({ campaign, EntryForm }) {
  const { giftImage } = campaign;
  const status = getEntryStatus(campaign, Boolean(EntryForm));
  const milestone = new Intl.NumberFormat('en-US').format(campaign.milestone);
  const title = `${milestone}-subscriber ${campaign.name}`;

  return (
    <GiveawayLayout campaignName={campaign.name}>
      <Seo
        title={title}
        description={campaign.description}
        canonicalPath={giveawayPath}
        noindex={status === GIVEAWAY_STATUS.COMING_SOON}
      />
      <main className="marketing-container giveaway-main">
        <section className="giveaway-hero" aria-labelledby="giveaway-title">
          <div className="giveaway-hero-copy">
            <h1 id="giveaway-title">
              <span className="giveaway-milestone">{milestone} subscribers</span>{' '}
              <span className="giveaway-thanks">Thank you.</span>
            </h1>
            <p>{campaign.description}</p>
            <GiveawayEntryCard campaign={campaign} milestone={milestone} status={status} EntryForm={EntryForm} />
            <a className="giveaway-button" href="#featured-gift">
              Explore the gift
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
      </main>
    </GiveawayLayout>
  );
}

export default function YouTubeGiveawayPage() {
  return <YouTubeGiveaway campaign={giveawayCampaign} />;
}
