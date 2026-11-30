import React from 'react';
import { ArrowDown, CalendarDays, Package, PenLine, Milk } from 'lucide-react';
import Seo from '../../../shared/components/Seo';
import GiveawayLayout from './GiveawayLayout';
import GiveawayEntryForm from './GiveawayEntryForm';
import { useGiveawayStatus } from './giveawayApi';
import { formatPrizeValue, giveawayCampaign, giveawayPath } from './giveawayCampaign';

const prizeIcons = { bottle: Milk, calendar: CalendarDays, pen: PenLine, box: Package };

export default function YouTubeGiveawayPage() {
  const campaign = giveawayCampaign;
  const status = useGiveawayStatus();
  const { giftImage } = campaign;
  const prizes = status.prizeItems ?? campaign.prizes;
  const prizesConfirmed = Boolean(status.prizeItems);
  const milestone = new Intl.NumberFormat('en-US').format(campaign.milestone);
  const title = `${milestone}-subscriber ${campaign.name}`;

  return (
    <GiveawayLayout campaignName={campaign.name}>
      <Seo
        title={title}
        description={campaign.description}
        canonicalPath={giveawayPath}
        noindex={status.status === 'COMING_SOON'}
      />
      <main className="marketing-container giveaway-main">
        <section className="giveaway-hero" aria-labelledby="giveaway-title">
          <div className="giveaway-hero-copy">
            <h1 id="giveaway-title">
              <span className="giveaway-milestone">{milestone} subscribers</span>{' '}
              <span className="giveaway-thanks">Thank you.</span>
            </h1>
            <p>{campaign.description}</p>
            <GiveawayEntryForm status={status} milestone={milestone} />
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
              {prizesConfirmed ? 'Featured gift' : 'Proposed gift'}
              <span aria-hidden="true">/</span>
              {giftImage.caption}
            </figcaption>
          </figure>
        </section>

        <section className="giveaway-gift" aria-labelledby="featured-gift">
          <div className="giveaway-section-heading">
            <h2 id="featured-gift" tabIndex={-1}>Inside the gift box</h2>
            {!prizesConfirmed && <p>Proposed items. Final selection to be confirmed.</p>}
          </div>
          <ul className="giveaway-prizes">
            {prizes.map(({ name, description, icon }, index) => {
              const Icon = prizeIcons[icon ?? campaign.prizes[index]?.icon] || Package;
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
            Approximate retail value <strong>{formatPrizeValue(status.prizeValueCents) ?? 'To be confirmed'}</strong>
          </p>
        </section>
      </main>
    </GiveawayLayout>
  );
}
