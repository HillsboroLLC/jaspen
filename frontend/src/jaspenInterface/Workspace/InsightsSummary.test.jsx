import React from 'react';
import { render, screen } from '@testing-library/react';
import InsightsSummary from './InsightsSummary';

test('evidence coverage stays visible and keeps its value as the decision is scored', () => {
  const { rerender } = render(<InsightsSummary evidenceCoverage={45} />);
  expect(screen.getByText('Evidence Coverage')).toBeInTheDocument();
  expect(screen.getByText('45%')).toBeInTheDocument();

  rerender(<InsightsSummary evidenceCoverage={45} scorecardGenerating />);
  expect(screen.getByRole('status')).toHaveTextContent('Building scorecard…');
  expect(screen.getByText('45%')).toBeInTheDocument();

  rerender(<InsightsSummary evidenceCoverage={45} scorecard={{ jaspen_score: 71, confidence: 83 }} />);
  expect(screen.getByText('Evidence Coverage')).toBeInTheDocument();
  expect(screen.getByText('45%')).toBeInTheDocument();
  expect(screen.getByText('71 / 100')).toBeInTheDocument();
  expect(screen.queryByText('83%')).not.toBeInTheDocument();
});

test('a missing score stays absent and a recorded zero remains visible', () => {
  const { rerender } = render(<InsightsSummary evidenceCoverage={0} scorecard={{ score: null }} />);
  expect(screen.queryByText('Score')).not.toBeInTheDocument();
  rerender(<InsightsSummary evidenceCoverage={0} scorecard={{ score: 0 }} />);
  expect(screen.getByText('0 / 100')).toBeInTheDocument();
});
