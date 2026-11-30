import React from 'react';
import { faYoutube } from '@fortawesome/free-brands-svg-icons';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { Link } from 'react-router-dom';
import { giveawayCampaign, youtubeChannelUrl } from './giveawayCampaign';
import '../MarketingPages.css';
import './YouTubeGiveawayPage.css';

export default function GiveawayLayout({ campaignName = giveawayCampaign.name, children }) {
  return (
    <div className="youtube-giveaway">
      <header className="giveaway-header">
        <div className="marketing-container giveaway-header-inner">
          <Link to="/" className="giveaway-brand" aria-label="Jaspen home">JASPEN</Link>
          <div className="giveaway-header-campaign">
            <a className="giveaway-youtube-mark" href={youtubeChannelUrl} aria-label="JASPEN on YouTube">
              <FontAwesomeIcon icon={faYoutube} aria-hidden="true" />
            </a>
            <span className="giveaway-header-label">{campaignName}</span>
          </div>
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
