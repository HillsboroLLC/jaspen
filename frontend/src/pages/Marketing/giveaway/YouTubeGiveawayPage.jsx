import React from 'react';
import { ArrowDown, ArrowUpRight, CalendarDays, Package, PenLine, Milk } from 'lucide-react';
import Seo from '../../../shared/components/Seo';
import GiveawayLayout from './GiveawayLayout';
import GiveawayEntryForm from './GiveawayEntryForm';
import { useGiveawayStatus } from './giveawayApi';
import { formatPrizeValue, giveawayCampaign, giveawayGiftDetails, giveawayPath, youtubeChannelUrl } from './giveawayCampaign';

const prizeIcons = { bottle: Milk, calendar: CalendarDays, pen: PenLine, box: Package };

export default function YouTubeGiveawayPage() {
  const campaign = giveawayCampaign;
  const status = useGiveawayStatus();
  const { giftImage } = campaign;
  const prizes = status.prizeItems ?? campaign.prizes;
  const prizesConfirmed = Boolean(status.prizeItems);
  const prizeValue = formatPrizeValue(status.prizeValueCents);
  const approachingMilestone = status.status === 'COMING_SOON' && !status.opensAt;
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
            <h1 id="giveaway-title" className={approachingMilestone ? 'giveaway-title-upcoming' : undefined}>
              <span className="giveaway-milestone">
                {approachingMilestone ? `The road to ${milestone} subscribers.` : `${milestone} subscribers`}
              </span>{' '}
              <span className="giveaway-thanks">{approachingMilestone ? 'A special thank-you is on the way.' : 'Thank you.'}</span>
            </h1>
            <p>{campaign.description}</p>
            <GiveawayEntryForm status={status} />
            <div className="giveaway-hero-actions">
              <a className="giveaway-button" href="#featured-gift">
                Explore the gift
                <ArrowDown aria-hidden="true" size={16} />
              </a>
              <a className="giveaway-channel-link" href={youtubeChannelUrl}>
                Visit our YouTube channel
                <ArrowUpRight aria-hidden="true" size={16} />
              </a>
            </div>
          </div>

          <figure className="giveaway-figure">
            <div className="giveaway-photo">
              <img src={giftImage.src} alt={giftImage.alt} width={giftImage.width} height={giftImage.height} />
            </div>
            <figcaption>{prizesConfirmed ? 'Featured gift' : 'More items to come'}</figcaption>
          </figure>
        </section>

        <section className="giveaway-gift" aria-labelledby="featured-gift">
          <div className="giveaway-section-heading">
            <h2 id="featured-gift" tabIndex={-1}>Inside the gift box</h2>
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
            {prizeValue ? <>Approximate retail value <strong>{prizeValue}</strong></> : giveawayGiftDetails}
          </p>
        </section>
      </main>
    </GiveawayLayout>
  );
}
