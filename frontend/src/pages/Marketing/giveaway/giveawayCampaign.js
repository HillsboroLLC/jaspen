import bottleReference from './bottle-reference.jpg';

export const giveawayPath = '/youtube/giveaway';

export const GIVEAWAY_STATUS = {
  COMING_SOON: 'coming-soon',
  ACTIVE: 'active',
  CLOSED: 'closed',
};

export function getEntryStatus(campaign, hasEntryForm, now = Date.now()) {
  const { COMING_SOON, ACTIVE, CLOSED } = GIVEAWAY_STATUS;
  if (campaign.status === CLOSED) return CLOSED;

  const opensAt = Date.parse(campaign.opensAt);
  const closesAt = Date.parse(campaign.closesAt);
  const ready = campaign.status === ACTIVE && hasEntryForm
    && campaign.rulesUrl && campaign.rulesApproved
    && campaign.privacyUrl && campaign.privacyApproved
    && campaign.datesApproved && campaign.entrySystemTested && campaign.eligibility
    && opensAt < closesAt;

  if (!ready || now < opensAt) return COMING_SOON;
  return now < closesAt ? ACTIVE : CLOSED;
}

export const giveawayCampaign = {
  milestone: 500,
  name: 'YouTube giveaway',
  description: 'Thank you for being part of the Jaspen YouTube community. We’re putting together a special gift to celebrate our first subscriber milestone.',
  status: GIVEAWAY_STATUS.COMING_SOON,
  opensAt: null,
  closesAt: null,
  datesApproved: false,
  rulesApproved: false,
  privacyApproved: false,
  entrySystemTested: false,
  eligibility: 'U.S. residents age 18 or older',
  retailValue: null,
  prizesConfirmed: false,
  rulesUrl: `${giveawayPath}/rules`,
  privacyUrl: `${giveawayPath}/privacy`,
  giftImage: {
    src: bottleReference,
    alt: 'Reference photo of a Monaco Blue bottle with vertical JASPEN personalization',
    caption: 'Bottle reference',
    width: 518,
    height: 812,
  },
  prizes: [
    {
      name: 'Personalized LARQ PureVis bottle',
      description: 'A Monaco Blue bottle with JASPEN personalization.',
      icon: 'bottle',
    },
    {
      name: 'Jaspen coloring-book calendar',
      description: 'A custom calendar with pages to color.',
      icon: 'calendar',
    },
    {
      name: 'Jaspen metal pen',
      description: 'A branded metal pen for planning and notes.',
      icon: 'pen',
    },
    {
      name: 'Jaspen gift box',
      description: 'Branded packaging for the gift set.',
      icon: 'box',
    },
  ],
};
