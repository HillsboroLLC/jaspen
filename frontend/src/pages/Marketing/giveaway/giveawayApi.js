import { useEffect, useState } from 'react';
import API_BASE from '../../../config/apiBase';
import { giveawaySlug } from './giveawayCampaign';

const endpoint = `${API_BASE}/api/v1/public/giveaways/${giveawaySlug}`;
const previewStatus = { status: 'COMING_SOON' };

async function giveawayRequest(path, options = {}) {
  const response = await fetch(`${endpoint}${path}`, { ...options, credentials: 'omit', cache: 'no-store' });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(result.error || 'Giveaway service is unavailable. Please try again later.');
  }
  return result;
}

export function useGiveawayStatus() {
  const [status, setStatus] = useState(previewStatus);

  useEffect(() => {
    const controller = new AbortController();
    giveawayRequest('', { signal: controller.signal })
      .then((result) => setStatus(result?.status ? result : previewStatus))
      .catch(() => {});
    return () => controller.abort();
  }, []);

  return status;
}

export function postGiveaway(path, data) {
  return giveawayRequest(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}
