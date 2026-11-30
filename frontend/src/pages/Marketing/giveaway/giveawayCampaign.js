import bottleReference from './bottle-reference.jpg';

export const giveawayPath = '/youtube/giveaway';

export const giveawayCampaign = {
  milestone: 500,
  name: 'YouTube giveaway',
  description: 'Thank you for being part of the Jaspen YouTube community. We’re putting together a special gift to celebrate our first subscriber milestone.',
  status: 'coming-soon',
  showEntryForm: false,
  entryDates: null,
  eligibility: null,
  retailValue: null,
  prizesConfirmed: false,
  rulesUrl: null,
  privacyUrl: null,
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
