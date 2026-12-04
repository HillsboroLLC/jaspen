import { useEffect, useState } from 'react';
import API_BASE from '../../config/apiBase';

// The Free plan's monthly allowance comes from the billing catalog, which reports what a new Free account
// receives in this environment. The frontend holds no copy of the number: until the catalog (or the
// member's own billing status) answers, displays show a neutral placeholder, never a guess that could be
// another environment's allowance.

let cachedCredits = null;
let pending = null;

function readCatalogCredits(data) {
  const value = Number(data?.plans?.free?.monthly_credits);
  return Number.isFinite(value) && value > 0 ? value : null;
}

/** The allowance already loaded on this page, or null. */
export function knownFreePlanCredits() {
  return cachedCredits;
}

export function loadFreePlanCredits() {
  if (cachedCredits != null) return Promise.resolve(cachedCredits);
  if (typeof fetch !== 'function') return Promise.resolve(null);
  if (!pending) {
    pending = fetch(`${API_BASE}/api/v1/billing/catalog`, { credentials: 'include' })
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => {
        cachedCredits = readCatalogCredits(data);
        return cachedCredits;
      })
      .catch(() => null)
      .finally(() => { pending = null; });
  }
  return pending;
}

/** Test helper: forget the loaded allowance. */
export function resetFreePlanCredits() {
  cachedCredits = null;
  pending = null;
}

/**
 * The member's own monthly allowance as billing status reports it, or null when there is none to read.
 * Zero is a real allowance (an account set to receive no monthly credits) and is kept; only a missing,
 * empty or non-numeric value means "not known".
 */
export function readAccountLimit(value) {
  if (value == null || typeof value === 'boolean') return null;
  if (typeof value === 'string' && value.trim() === '') return null;
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}

/**
 * The Free plan's monthly allowance, or null while it is not yet known. ``accountLimit`` (the member's
 * own ``monthly_credit_limit`` from billing status) wins whenever it is a real value, zero included: it
 * is what that account receives. Otherwise the catalog's Free definition is used.
 */
export function useFreePlanCredits(accountLimit) {
  const [credits, setCredits] = useState(cachedCredits);
  useEffect(() => {
    let cancelled = false;
    if (cachedCredits == null) {
      loadFreePlanCredits().then((value) => {
        if (!cancelled && value != null) setCredits(value);
      });
    }
    return () => { cancelled = true; };
  }, []);
  const own = readAccountLimit(accountLimit);
  if (own != null) return own;
  return credits ?? null;
}

export function formatCredits(value) {
  if (value == null) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString('en-US') : null;
}
