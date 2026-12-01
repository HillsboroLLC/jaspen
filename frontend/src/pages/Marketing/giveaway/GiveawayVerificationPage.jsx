import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import Seo from '../../../shared/components/Seo';
import GiveawayLayout from './GiveawayLayout';
import { postGiveaway } from './giveawayApi';
import { giveawayPath } from './giveawayCampaign';

const invalidMessage = 'This verification link is invalid, expired, or already used.';

export default function GiveawayVerificationPage() {
  const attempted = useRef(false);
  const [message, setMessage] = useState('Verifying your giveaway entry…');

  useEffect(() => {
    if (attempted.current) return;
    attempted.current = true;
    const token = new URLSearchParams(window.location.hash.slice(1)).get('token');
    if (window.location.hash) {
      window.history.replaceState(window.history.state, '', window.location.pathname);
    }
    if (!token || !/^[A-Za-z0-9_-]{43}$/.test(token)) {
      setMessage(invalidMessage);
      return;
    }
    postGiveaway('/verify', { token }).then(
      (result) => setMessage(result.message),
      (error) => setMessage(error.message),
    );
  }, []);

  return (
    <GiveawayLayout>
      <Seo
        title="Verify your giveaway entry"
        description="Confirm your email address for the JASPEN YouTube giveaway."
        canonicalPath={`${giveawayPath}/verify`}
        noindex
      />
      <main className="marketing-container giveaway-main giveaway-policy-page">
        <header className="giveaway-policy-heading">
          <h1>Giveaway verification</h1>
          <p role="status">{message}</p>
        </header>
        <Link to={giveawayPath} className="giveaway-back">Back to the giveaway</Link>
      </main>
    </GiveawayLayout>
  );
}
