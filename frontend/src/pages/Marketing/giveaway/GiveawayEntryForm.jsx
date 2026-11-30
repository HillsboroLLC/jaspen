import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { formatGiveawayDate, giveawayCampaign, giveawayDateAnnouncement } from './giveawayCampaign';
import { postGiveaway } from './giveawayApi';

const jurisdictions = (
  'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH ' +
  'NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'
).split(' ');

const stateNames = [
  'Alabama', 'Alaska', 'Arizona', 'Arkansas', 'California', 'Colorado', 'Connecticut', 'Delaware',
  'District of Columbia', 'Florida', 'Georgia', 'Hawaii', 'Idaho', 'Illinois', 'Indiana', 'Iowa',
  'Kansas', 'Kentucky', 'Louisiana', 'Maine', 'Maryland', 'Massachusetts', 'Michigan', 'Minnesota',
  'Mississippi', 'Missouri', 'Montana', 'Nebraska', 'Nevada', 'New Hampshire', 'New Jersey',
  'New Mexico', 'New York', 'North Carolina', 'North Dakota', 'Ohio', 'Oklahoma', 'Oregon',
  'Pennsylvania', 'Rhode Island', 'South Carolina', 'South Dakota', 'Tennessee', 'Texas', 'Utah',
  'Vermont', 'Virginia', 'Washington', 'West Virginia', 'Wisconsin', 'Wyoming',
];

const residenceOptions = jurisdictions.map((code, index) => ({ code, name: stateNames[index] }));

const statusLabels = { COMING_SOON: 'Coming soon', OPEN: 'Open for entries', CLOSED: 'Closed' };

export default function GiveawayEntryForm({ status }) {
  const isOpen = status.status === 'OPEN';
  const openingDate = formatGiveawayDate(status.opensAt);
  const [submitting, setSubmitting] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [showResend, setShowResend] = useState(false);
  const [feedback, setFeedback] = useState('');

  async function submit(event) {
    event.preventDefault();
    if (!isOpen || submitting || accepted) return;
    const data = new FormData(event.currentTarget);
    setSubmitting(true);
    setFeedback('');
    try {
      const result = await postGiveaway('/entries', {
        name: data.get('name'),
        email: data.get('email'),
        residence: data.get('residence'),
        ageEligible: data.has('ageEligible'),
        acceptRules: data.has('acceptRules'),
        acknowledgePrivacy: data.has('acknowledgePrivacy'),
        rulesVersion: status.rulesVersion,
        privacyVersion: status.privacyVersion,
        website: data.get('website'),
      });
      setAccepted(true);
      setFeedback(result.message);
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  async function resend(event) {
    event.preventDefault();
    if (!isOpen || submitting) return;
    const email = new FormData(event.currentTarget).get('email');
    setSubmitting(true);
    setFeedback('');
    try {
      setFeedback((await postGiveaway('/resend', { email })).message);
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="giveaway-entry-details" aria-labelledby="giveaway-entry-heading">
      <div className="giveaway-entry-heading">
        <h2 id="giveaway-entry-heading">Giveaway entry</h2>
        <span className="giveaway-status">{statusLabels[status.status]}</span>
      </div>
      {status.status === 'COMING_SOON' && (
        <p className="giveaway-opening">{openingDate ? `Entries open ${openingDate}.` : giveawayDateAnnouncement}</p>
      )}
      {isOpen && <p className="giveaway-opening">Entry and email verification deadline: {formatGiveawayDate(status.closesAt)}.</p>}
      {status.status === 'CLOSED' && <p>This giveaway is closed.</p>}
      {!accepted && (
        <form aria-label="Giveaway entry form" onSubmit={submit}>
          <fieldset disabled={!isOpen || submitting} className="giveaway-entry-fields">
            <label>Name <input name="name" type="text" maxLength={120} autoComplete="name" required /></label>
            <label>Email address <input name="email" type="email" maxLength={254} autoComplete="email" required /></label>
            <label className="giveaway-entry-wide">
              State or jurisdiction of residence
              <select name="residence" defaultValue="" autoComplete="address-level1" required>
                <option value="">Select your state or D.C.</option>
                {residenceOptions.map(({ code, name }) => <option key={code} value={code}>{name}</option>)}
              </select>
            </label>
            <label className="giveaway-checkbox">
              <input name="ageEligible" type="checkbox" aria-describedby="giveaway-eligibility-exclusions" required />
              I am 18 or older, a legal resident of one of the 50 United States or Washington, D.C., and eligible under the Official Rules.
            </label>
            <p id="giveaway-eligibility-exclusions" className="giveaway-entry-wide">
              The sponsor’s employees and officers, people administering the giveaway, and members of their immediate households are ineligible.
            </p>
            <label className="giveaway-checkbox"><input name="acceptRules" type="checkbox" required /> I accept the Official Rules.</label>
            <label className="giveaway-checkbox"><input name="acknowledgePrivacy" type="checkbox" required /> I acknowledge the Giveaway Privacy Notice.</label>
            {isOpen && <div hidden><label>Leave blank <input name="website" type="text" tabIndex={-1} autoComplete="off" /></label></div>}
            <button type="submit">{submitting ? 'Please wait…' : 'Enter the giveaway'}</button>
          </fieldset>
        </form>
      )}
      <p role="status">{feedback}</p>
      {isOpen && !showResend && (
        <button className="giveaway-text-button" type="button" onClick={() => setShowResend(true)}>
          Resend a verification email
        </button>
      )}
      {isOpen && showResend && (
        <form aria-label="Resend verification email" onSubmit={resend}>
          <fieldset disabled={submitting} className="giveaway-entry-fields">
            <label className="giveaway-entry-wide">
              Email address for verification
              <input name="email" type="email" maxLength={254} autoComplete="email" required />
            </label>
            <button type="submit">Resend verification email</button>
          </fieldset>
        </form>
      )}
      <p>Free to enter. No purchase necessary.</p>
      <p>Entering this giveaway does not create a JASPEN account or subscribe you to JASPEN marketing communications. We'll request shipping information only if you're selected as a winner.</p>
      <ul className="giveaway-policies">
        <li><Link to={giveawayCampaign.rulesUrl}>Official Rules</Link></li>
        <li><Link to={giveawayCampaign.privacyUrl}>Giveaway Privacy Notice</Link></li>
      </ul>
    </section>
  );
}
