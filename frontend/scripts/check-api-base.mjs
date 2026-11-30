// Vercel previews need an explicitly configured backend.
const vercelEnv = (process.env.VERCEL_ENV || process.env.REACT_APP_VERCEL_ENV || '').trim().toLowerCase();

if (vercelEnv && vercelEnv !== 'production') {
  let apiBase;
  try {
    apiBase = new URL(process.env.REACT_APP_API_BASE);
  } catch {
    // A missing or malformed URL is handled by the validation below.
  }

  if (apiBase?.protocol !== 'https:' || apiBase.hostname.replace(/\.$/, '') === 'api.jaspen.ai') {
    console.error('[api-base] Set REACT_APP_API_BASE to an isolated HTTPS backend for Vercel previews.');
    process.exitCode = 1;
  }
}
