import { formatRenewalDate } from './dateUtils';

const realTimeZone = Intl.DateTimeFormat.prototype.resolvedOptions;

beforeAll(() => {
  Intl.DateTimeFormat.prototype.resolvedOptions = function resolvedOptions() {
    return { ...realTimeZone.call(this), timeZone: 'UTC' };
  };
});

afterAll(() => {
  Intl.DateTimeFormat.prototype.resolvedOptions = realTimeZone;
});

describe('formatRenewalDate', () => {
  it('shows the billing period end the server sends, not the period start', () => {
    // The staging Free account: the period started Dec 2 and renews Jan 2.
    expect(formatRenewalDate({
      cycle_reset_at: '2026-12-02T03:13:08',
      cycle_renews_at: '2027-01-02T03:13:08',
    })).toBe('Jan 2, 2027');
  });

  it('falls back to one month after the last reset when the server sends no renewal', () => {
    expect(formatRenewalDate({ cycle_reset_at: '2026-12-02T03:13:08' })).toBe('Jan 2, 2027');
  });

  it('uses the caller fallback when nothing is known', () => {
    expect(formatRenewalDate(null, 'Next cycle')).toBe('Next cycle');
    expect(formatRenewalDate({}, null)).toBeNull();
    expect(formatRenewalDate({})).toBe('your next billing date');
  });
});
