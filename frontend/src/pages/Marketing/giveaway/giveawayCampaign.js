import bottleReference from './bottle-reference.jpg';

export const giveawayPath = '/youtube/giveaway';

export const giveawaySlug = 'youtube-500';
export const giveawayContact = 'giveaways@jaspen.ai';
export const youtubeChannelUrl = 'https://www.youtube.com/@discoverjaspen';
export const giveawayGiftDetails = 'Gift package details and value will be updated before entries open.';

const dateFormat = new Intl.DateTimeFormat('en-US', {
  dateStyle: 'long',
  timeStyle: 'short',
  timeZone: 'America/New_York',
});

export function formatGiveawayDate(value) {
  return Number.isFinite(Date.parse(value)) ? `${dateFormat.format(new Date(value))} ET` : null;
}

export function formatPrizeValue(cents) {
  return Number.isInteger(cents)
    ? new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(cents / 100)
    : null;
}

export const giveawayCampaign = {
  milestone: 500,
  name: 'YouTube giveaway',
  description: 'Thank you for being part of the Jaspen YouTube community. We’re putting together a special gift to celebrate our first subscriber milestone.',
  rulesUrl: `${giveawayPath}/rules`,
  privacyUrl: `${giveawayPath}/privacy`,
  giftImage: {
    src: bottleReference,
    alt: 'Reference photo of a Monaco Blue bottle with vertical JASPEN personalization',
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

export const giveawayDateAnnouncement =
  `Entry dates will be announced after JASPEN reaches ${new Intl.NumberFormat('en-US').format(giveawayCampaign.milestone)} YouTube subscribers.`;
