import React from 'react';
import { ArrowLeft } from 'lucide-react';
import { Link } from 'react-router-dom';
import Seo from '../../../shared/components/Seo';
import GiveawayLayout from './GiveawayLayout';
import { useGiveawayStatus } from './giveawayApi';
import { formatGiveawayDate, formatPrizeValue, giveawayCampaign, giveawayContact, giveawayDateAnnouncement, giveawayPath } from './giveawayCampaign';

const youtubeGuidelines = 'https://support.google.com/youtube/answer/9288567';

function SponsorContact({ approved }) {
  return (
    <>
      <p>Hillsboro Row LLC, doing business as JASPEN</p>
      <address>
        c/o Northwest Registered Agent Service, Inc.<br />
        4030 Wake Forest Road, Ste 349<br />
        Raleigh, NC 27609<br />
        <a href={`mailto:${giveawayContact}`}>{giveawayContact}</a>
      </address>
      {!approved && <p>Use of the registered agent address for giveaway correspondence is pending sponsor confirmation and legal review.</p>}
    </>
  );
}

function PolicyPage({ title, description, path, approved, children }) {
  return (
    <GiveawayLayout>
      <Seo title={title} description={description} canonicalPath={path} noindex />
      <main className="marketing-container giveaway-main giveaway-policy-page">
        <Link to={giveawayPath} className="giveaway-back">
          <ArrowLeft size={16} aria-hidden="true" />
          Back to the giveaway
        </Link>
        <header className="giveaway-policy-heading">
          {!approved && <span className="giveaway-status">Development draft</span>}
          <h1>{title}</h1>
          <p>{description}</p>
        </header>
        {children}
      </main>
    </GiveawayLayout>
  );
}

function EntryDate({ date }) {
  const label = formatGiveawayDate(date);
  return label ? <time dateTime={date}>{label}</time> : null;
}

export function GiveawayRulesPage() {
  const status = useGiveawayStatus();
  const prizes = status.prizeItems ?? giveawayCampaign.prizes;
  const approved = Boolean(status.rulesVersion);

  return (
    <PolicyPage
      title="Official Rules"
      description={`JASPEN YouTube giveaway celebrating ${giveawayCampaign.milestone} subscribers.${approved ? '' : ' Final approval is required before entries open.'}`}
      approved={approved}
      path={giveawayCampaign.rulesUrl}
    >
      <section>
        <h2>Sponsor and contact</h2>
        <SponsorContact approved={approved} />
        {status.effectiveAt && <p>Effective date · <EntryDate date={status.effectiveAt} /></p>}
      </section>
      <section>
        <h2>Eligibility</h2>
        <p>Open to legal residents of the 50 United States and Washington, D.C., who are 18 or older at the time of entry. The sponsor’s employees and officers, people directly administering the giveaway, and members of their immediate households are ineligible. Void where prohibited or restricted by law.</p>
      </section>
      <section>
        <h2>No purchase or payment necessary</h2>
        <p>Entry is free. You can enter without a JASPEN account or without subscribing to JASPEN on YouTube, liking a video, commenting, or sharing content.</p>
      </section>
      <section>
        <h2>Entry period</h2>
        <p>Entries open after JASPEN reaches {giveawayCampaign.milestone} YouTube subscribers and the sponsor authorizes opening. The entry period is 14 calendar days, measured in America/New_York.</p>
        {status.opensAt && status.closesAt ? (
          <>
            <p>Opening date and time · <EntryDate date={status.opensAt} /></p>
            <p>Entry and email verification deadline · <EntryDate date={status.closesAt} /></p>
          </>
        ) : <p><strong>{giveawayDateAnnouncement}</strong></p>}
      </section>
      <section>
        <h2>How to enter</h2>
        <p>During the entry period, use the <Link to={giveawayPath}>giveaway form</Link> to provide your name, email address and state or jurisdiction of residence, confirm eligibility, accept these rules, and acknowledge the Giveaway Privacy Notice. Follow the single-use email link before the entry deadline. Only eligible, verified entries are included in the drawing.</p>
        <p>Limit one entry per person for this giveaway. Multiple email addresses do not increase the entry limit.</p>
      </section>
      <section>
        <h2>Prize and approximate retail value</h2>
        <p>One winner will receive one complete JASPEN gift package. {status.prizeItems ? 'The package includes the following items.' : 'The proposed items are listed below. Final contents will be published before entries open.'}</p>
        <ul>{prizes.map(({ name, description }) => <li key={name}>{name} · {description}</li>)}</ul>
        <p>Approximate retail value · {formatPrizeValue(status.prizeValueCents) ?? 'To be confirmed'}</p>
        <p>The prize has no cash alternative and is nontransferable except as necessary and permitted by law. JASPEN may substitute an unavailable item with an item of equal or greater value. The winner is responsible for applicable taxes.</p>
      </section>
      <section>
        <h2>Winner selection and odds</h2>
        <p>One potential winner will be selected by a random electronic drawing within three calendar days after entry closes. Each eligible, verified entry has an equal chance. Odds depend on the number of eligible entries.</p>
      </section>
      <section>
        <h2>Notification, eligibility verification and alternates</h2>
        <p>JASPEN will notify the potential winner at their registered email address. They have seven calendar days from notification to respond. JASPEN may verify age, legal residence and other eligibility requirements before confirming the award.</p>
        <p>If the potential winner declines, is ineligible, or fails to respond on time, JASPEN may select an alternate at random from the remaining eligible, verified entries. JASPEN will keep private winner information confidential.</p>
      </section>
      <section>
        <h2>Prize fulfillment</h2>
        <p>JASPEN will request a delivery address only from the selected winner after confirming eligibility. JASPEN will pay standard shipping to an eligible U.S. delivery address and aims to fulfill the prize within 30 calendar days after receiving the required information.</p>
      </section>
      <section>
        <h2>Fair administration and disqualification</h2>
        <p>JASPEN may reject fraudulent, automated, duplicate or otherwise ineligible entries and take steps necessary to administer the giveaway fairly under these rules and applicable law. Sharing an internet connection alone is not grounds for disqualification.</p>
        <p>Entries that violate the <a href={youtubeGuidelines}>YouTube Community Guidelines</a> will be disqualified.</p>
      </section>
      <section>
        <h2>YouTube</h2>
        <p>YouTube does not sponsor, endorse, or administer this giveaway. By entering, you release YouTube from any liability related to this giveaway.</p>
      </section>
      <section>
        <h2>Applicable law</h2>
        <p>The giveaway is subject to applicable federal, state, and local laws.</p>
      </section>
      <section>
        <h2>Privacy</h2>
        <p>JASPEN uses entrant information for giveaway administration and lawful recordkeeping. Entering does not create an account or authorize marketing. The <Link to={giveawayCampaign.privacyUrl}>Giveaway Privacy Notice</Link> explains how information is used, protected, and deleted.</p>
      </section>
    </PolicyPage>
  );
}

export function GiveawayPrivacyPage() {
  const status = useGiveawayStatus();
  const approved = Boolean(status.privacyVersion);

  return (
    <PolicyPage
      title="Giveaway Privacy Notice"
      description={`How JASPEN handles information for the ${giveawayCampaign.milestone}-subscriber YouTube giveaway.${approved ? '' : ' Final approval is required before entries open.'}`}
      approved={approved}
      path={giveawayCampaign.privacyUrl}
    >
      <section>
        <h2>Responsible organization</h2>
        <SponsorContact approved={approved} />
      </section>
      <section>
        <h2>Information we collect and why</h2>
        <p>We collect your name, email address, age and eligibility declarations, and state or jurisdiction. We record entry and verification timestamps, verification status, and the versions of the rules you accepted and the notice you acknowledged. We use limited security information for rate limiting, duplicate prevention, fraud prevention, and auditing.</p>
        <p>We use this information to administer entries, verify email and eligibility, prevent abuse, select and notify a winner, fulfill the prize, and maintain legally required administrative records. We request mailing and shipping information only from the selected winner after confirming eligibility.</p>
      </section>
      <section>
        <h2>Accounts and marketing</h2>
        <p><strong>Entering this giveaway does not create a JASPEN account or subscribe you to JASPEN marketing communications.</strong></p>
        <p>Participation does not authorize future marketing. We use entry information exclusively for giveaway administration and lawful recordkeeping. Any future optional marketing enrollment requires appropriate separate consent.</p>
      </section>
      <section>
        <h2>Service providers and security</h2>
        <p>{status.disclosures?.serviceProviders ?? 'Our giveaway uses JASPEN’s existing hosting, database and rate-limiting infrastructure and transactional SMTP email delivery. Fulfillment providers may receive the winner’s delivery information as needed to ship the prize. The production vendors and processor disclosures will be confirmed before entries open.'}</p>
        <p>We use access controls, encrypted transmission and storage of name, email, and shipping information, abuse controls, and an audit trail for administrative actions.</p>
      </section>
      <section>
        <h2>Retention and deletion</h2>
        <p>We delete unsuccessful entrants’ personal entry information from operational systems within 90 days after entries close, unless a legal obligation requires longer retention. We retain winner information only as long as reasonably necessary to fulfill the prize and satisfy required records, tax, and legal obligations. After operational deletion, we keep only the minimum evidence needed for compliance and audit.</p>
        <p>{status.disclosures?.backupRetention ?? 'Deleted records can remain in restricted backups until those backups expire. The backup retention schedule and the process for reapplying deletions after a restore will be confirmed before entries open.'}</p>
      </section>
      <section>
        <h2>Privacy requests and children’s privacy</h2>
        <p>To request access, correction, or deletion, email <a href={`mailto:${giveawayContact}`}>{giveawayContact}</a>. Deleting information needed to verify an entry before the drawing may require withdrawing the entry.</p>
        <p>The giveaway is limited to adults age 18 or older. We reject ineligible entries and handle any information received from an ineligible minor through our privacy and deletion procedures.</p>
      </section>
      <section>
        <h2>Changes</h2>
        <p>We may update this notice in accordance with applicable law. We will obtain appropriate separate consent before using giveaway information for unrelated marketing.</p>
      </section>
      <p>See the <Link to={giveawayCampaign.rulesUrl}>Official Rules</Link> for entry and eligibility details.</p>
    </PolicyPage>
  );
}
