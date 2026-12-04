import React from 'react';
import { formatCredits } from './freePlanCredits';
import './CreditsFigure.css';

// A credit allowance in running text. While the authoritative value is loading it renders a neutral
// placeholder of similar width instead of a number, so no environment ever shows another's allowance.
export default function CreditsFigure({ value }) {
  const text = formatCredits(value);
  if (text != null) return <span className="credits-figure">{text}</span>;
  return <span className="credits-figure credits-figure--pending" data-testid="credits-pending" aria-hidden="true" />;
}
