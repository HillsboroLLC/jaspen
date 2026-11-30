import React from 'react';
import { Link } from 'react-router-dom';
import { giveawayCampaign } from './giveawayCampaign';
import '../MarketingPages.css';
import './YouTubeGiveawayPage.css';

export default function GiveawayLayout({ campaignName = giveawayCampaign.name, children }) {
  return (
    <div className="youtube-giveaway">
      <header className="giveaway-header">
        <div className="marketing-container giveaway-header-inner">
          <Link to="/" className="giveaway-brand" aria-label="Jaspen home">JASPEN</Link>
          <span className="giveaway-header-label">{campaignName}</span>
        </div>
      </header>
      {children}
      <footer className="giveaway-footer">
        <div className="marketing-container giveaway-footer-inner">
          <Link to="/" className="giveaway-brand" aria-label="Jaspen home">JASPEN</Link>
          <p>© {new Date().getFullYear()} Jaspen. All rights reserved.</p>
        </div>
      </footer>
    </div>
  );
}
