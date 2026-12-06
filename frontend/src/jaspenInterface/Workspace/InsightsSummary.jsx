import React from 'react';

function Metric({ label, value, suffix, style }) {
  return (
    <div className="jas-insights-score-flat" style={style}>
      <span className="jas-insights-score-flat-label">{label}</span>
      <div className="jas-insights-readiness">
        <div className="jas-insights-readiness-bar">
          <div className="jas-insights-readiness-fill" style={{ width: `${value}%` }} />
        </div>
        <span className="jas-insights-score-flat-val">{Math.round(value)}{suffix}</span>
      </div>
    </div>
  );
}

export default function InsightsSummary({ evidenceCoverage, scorecard, scorecardGenerating }) {
  const score = [scorecard?.jaspen_score, scorecard?.score].find((candidate) => (
    candidate != null && String(candidate).trim() !== '' && Number.isFinite(Number(candidate))
  ));

  return (
    <>
      <Metric label="Evidence Coverage" value={evidenceCoverage} suffix="%" />
      {scorecardGenerating && (
        <div className="jas-insights-score-flat" role="status" style={{ marginTop: 10 }}>
          <span className="jas-insights-score-flat-label">Building scorecard…</span>
          <div className="jas-insights-readiness-bar">
            <div className="jas-insights-readiness-fill jas-insights-readiness-fill--pulse" style={{ width: '100%' }} />
          </div>
        </div>
      )}
      {score !== undefined && (
        <Metric label="Score" value={Math.max(0, Math.min(100, Number(score)))} suffix=" / 100" style={{ marginTop: 10 }} />
      )}
    </>
  );
}
