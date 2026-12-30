import vercelConfig from '../vercel.json';

const header = vercelConfig.headers
  .flatMap((entry) => entry.headers || [])
  .find((candidate) => candidate.key === 'Content-Security-Policy');

describe('production browser security policy', () => {
  test('is enforced and keeps executable script sources strict', () => {
    expect(header).toBeDefined();
    expect(header.value).toContain("script-src 'self'");
    expect(header.value).not.toContain("script-src 'self' 'unsafe-inline'");
    expect(header.value).not.toContain("script-src 'self' 'unsafe-eval'");
    expect(header.value).not.toContain('Content-Security-Policy-Report-Only');
  });

  test('needs no inline-script hashes because index.html runs no inline script', () => {
    // Trackers load from src/thirdPartyTracking.js, so a hash here would be stale.
    expect(header.value).not.toMatch(/'sha256-/);
    const fs = require('fs');
    const path = require('path');
    const html = fs.readFileSync(path.join(process.cwd(), 'public', 'index.html'), 'utf8');
    const executable = [...html.matchAll(/<script(?![^>]*\bsrc=)(?![^>]*ld\+json)[^>]*>/g)];
    expect(executable).toHaveLength(0);
  });

  test.each([
    'https://api.jaspen.ai',
    'https://js.stripe.com',
    'https://*.ingest.sentry.io',
    'https://fonts.googleapis.com',
    'https://fonts.gstatic.com',
    'https://www.googletagmanager.com',
    'https://*.googlesyndication.com',
    'https://adservice.google.com',
    'https://*.doubleclick.net',
    'https://*.analytics.google.com',
  ])('allows required production origin %s', (origin) => {
    expect(header.value).toContain(origin);
  });

  test('lets AdSense load its ad-quality frame on article pages', () => {
    const frameSrc = header.value.split(';').find((part) => part.trim().startsWith('frame-src'));
    expect(frameSrc).toContain('https://*.adtrafficquality.google');
  });
});

test('giveaway routes load directly and verification is neither cached nor indexed', () => {
  const routes = ['/youtube/giveaway', '/youtube/giveaway/rules', '/youtube/giveaway/privacy', '/youtube/giveaway/verify'];
  routes.forEach(source => expect(vercelConfig.rewrites).toContainEqual({ source, destination: '/index.html' }));
  const verify = vercelConfig.headers.find(rule => rule.source === routes[3]);
  expect(verify.headers).toEqual(expect.arrayContaining([
    { key: 'Cache-Control', value: 'no-store' },
    { key: 'Referrer-Policy', value: 'no-referrer' },
    { key: 'X-Robots-Tag', value: 'noindex, nofollow, noarchive' },
  ]));
});

test('a missing static file is never stored for long by a shared cache', () => {
  // Vercel's Create React App preset sends "s-maxage=31536000, immutable" for
  // /static/*, 404s included. A file requested moments before a release settles
  // would then stay "not found" at the CDN and leave the site unstyled.
  const rules = vercelConfig.headers.filter(rule => rule.source === '/static/(.*)');
  expect(rules).toHaveLength(1);
  const value = rules[0].headers.find(item => item.key === 'Cache-Control').value;
  expect(value).not.toContain('immutable');
  expect(Number(value.match(/s-maxage=(\d+)/)[1])).toBeLessThanOrEqual(60);
});
