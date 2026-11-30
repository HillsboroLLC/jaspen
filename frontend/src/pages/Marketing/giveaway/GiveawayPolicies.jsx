import React from 'react';
import { ArrowLeft } from 'lucide-react';
import { Link } from 'react-router-dom';
import Seo from '../../../shared/components/Seo';
import GiveawayLayout from './GiveawayLayout';
import { giveawayCampaign, giveawayPath } from './giveawayCampaign';

const youtubeGuidelines = 'https://support.google.com/youtube/answer/9288567';
const dateFormat = new Intl.DateTimeFormat('en-US', {
  dateStyle: 'long',
  timeStyle: 'short',
  timeZone: 'UTC',
});

function GiveawayDate({ date }) {
  return date && Number.isFinite(Date.parse(date))
    ? <time dateTime={date}>{dateFormat.format(new Date(date))} UTC</time>
    : <span>To be confirmed</span>;
}

function PolicyPage({ title, description, path, children }) {
  return (
    <GiveawayLayout>
      <Seo title={title} description={description} canonicalPath={path} noindex />
      <main className="marketing-container giveaway-main giveaway-policy-page">
        <Link to={giveawayPath} className="giveaway-back">
          <ArrowLeft size={16} aria-hidden="true" />
          Back to the giveaway
        </Link>
        <header className="giveaway-policy-heading">
          <span className="giveaway-status">Draft</span>
          <h1>{title}</h1>
          <p>{description}</p>
        </header>
        {children}
      </main>
    </GiveawayLayout>
  );
}

export function GiveawayRulesPage() {
  return (
    <PolicyPage
      title="Official Rules"
      description="Draft for review. Final rules must be reviewed and approved before entries open."
      path={giveawayCampaign.rulesUrl}
    >
      <section>
        <h2>Sponsor</h2>
        <p>Sponsor’s legal name, mailing address, and contact details: to be confirmed.</p>
      </section>
      <section>
        <h2>Eligibility</h2>
        <p>Proposed eligibility is {giveawayCampaign.eligibility}, subject to final legal review. Any exclusions and eligibility verification are to be confirmed.</p>
      </section>
      <section>
        <h2>No purchase necessary</h2>
        <p>The giveaway is free to enter. No purchase is necessary.</p>
      </section>
      <section>
        <h2>Entry dates</h2>
        <p>Opening: <GiveawayDate date={giveawayCampaign.opensAt} />.</p>
        <p>Closing: <GiveawayDate date={giveawayCampaign.closesAt} />.</p>
      </section>
      <section>
        <h2>Entry method</h2>
        <p>Once entries open, use the form on the <Link to={giveawayPath}>giveaway page</Link>. The giveaway celebrates the {giveawayCampaign.milestone}-subscriber milestone. Entries open on the approved opening date. Entrants do not need to subscribe, like, or comment. Final entry and eligibility verification steps are to be confirmed.</p>
      </section>
      <section>
        <h2>Entry limits</h2>
        <p>Entry limits and handling of duplicate entries: to be confirmed.</p>
      </section>
      <section>
        <h2>Prize and approximate retail value</h2>
        <p>The proposed gift includes these items:</p>
        <ul>
          {giveawayCampaign.prizes.map(({ name }) => <li key={name}>{name}</li>)}
        </ul>
        <p>Final prize contents and quantity: to be confirmed.</p>
        <p>Total approximate retail value: {giveawayCampaign.retailValue ?? 'To be confirmed'}.</p>
      </section>
      <section>
        <h2>Winner selection</h2>
        <p>Selection method and timing, number of winners, and odds disclosures: to be confirmed.</p>
      </section>
      <section>
        <h2>Winner notification</h2>
        <p>Proposed notification is by email. The timing, response deadline, and any alternate-winner procedure are to be confirmed.</p>
      </section>
      <section>
        <h2>Prize fulfillment</h2>
        <p>Shipping information will be requested only from selected winners. Fulfillment timing and terms are to be confirmed.</p>
      </section>
      <section>
        <h2>Disqualification</h2>
        <p>Entries that violate the <a href={youtubeGuidelines}>YouTube Community Guidelines</a> will be disqualified. Any additional grounds and procedures are to be confirmed.</p>
      </section>
      <section>
        <h2>YouTube</h2>
        <p>YouTube is not a sponsor of this giveaway. By entering, entrants release YouTube from any liability related to the giveaway.</p>
      </section>
      <section>
        <h2>Applicable legal requirements</h2>
        <p>Applicable federal, state, and local requirements, including any required disclosures and geographic restrictions, are subject to final legal review.</p>
      </section>
      <section>
        <h2>Privacy</h2>
        <p>Entry information will be used solely for giveaway administration and eligibility. Entering creates no JASPEN account and grants no marketing consent. See the <Link to={giveawayCampaign.privacyUrl}>Giveaway Privacy Notice</Link> for the planned handling of entrant and winner information.</p>
      </section>
    </PolicyPage>
  );
}

export function GiveawayPrivacyPage() {
  return (
    <PolicyPage
      title="Giveaway Privacy Notice"
      description="Draft for review. This notice will be finalized before entries open."
      path={giveawayCampaign.privacyUrl}
    >
      <section>
        <h2>Information and purpose</h2>
        <p>When entries open, JASPEN will use your name, email address, and any approved eligibility information solely to administer the giveaway, check eligibility, and contact selected winners. The preview form accepts no entries.</p>
      </section>
      <section>
        <h2>Accounts and marketing</h2>
        <p>Entering does not create a JASPEN account or authorize JASPEN marketing communications. Any future marketing use requires appropriate separate consent.</p>
      </section>
      <section>
        <h2>Shipping information</h2>
        <p>We’ll request a mailing address and any necessary shipping information only from selected winners, for prize fulfillment.</p>
      </section>
      <section>
        <h2>Retention and deletion</h2>
        <p>The retention period, deletion process, and privacy contact will be defined before entries open.</p>
      </section>
      <p>See the <Link to={giveawayCampaign.rulesUrl}>Official Rules</Link> for the proposed entry and eligibility details.</p>
    </PolicyPage>
  );
}
