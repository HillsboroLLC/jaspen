// A hosted preview must reach its configured backend without using the live API.
import { readFileSync } from 'node:fs';

const vercelEnv = (process.env.VERCEL_ENV || process.env.REACT_APP_VERCEL_ENV || '').trim().toLowerCase();

if ((process.env.VERCEL || vercelEnv) && vercelEnv !== 'production') {
  let apiBase;
  try {
    apiBase = new URL(process.env.REACT_APP_API_BASE);
  } catch {
    // Missing or malformed values fail the HTTPS check.
  }

  if (apiBase?.protocol !== 'https:' || apiBase.hostname.replace(/\.$/, '') === 'api.jaspen.ai') {
    console.error('[api-base] Set REACT_APP_API_BASE to an isolated HTTPS backend for Vercel previews.');
    process.exitCode = 1;
  } else {
    const config = JSON.parse(readFileSync(new URL('../vercel.json', import.meta.url), 'utf8'));
    const policy = config.headers.find(({ source }) => source === '/(.*)')
      ?.headers.find(({ key }) => key.toLowerCase() === 'content-security-policy')?.value;
    const origins = policy?.split(';').map(directive => directive.trim().split(/\s+/))
      .find(([name]) => name === 'connect-src');

    if (!origins?.includes(apiBase.origin)) {
      console.error('[api-base] Allow the isolated preview backend origin in the Vercel connect-src policy.');
      process.exitCode = 1;
    }
  }
}
