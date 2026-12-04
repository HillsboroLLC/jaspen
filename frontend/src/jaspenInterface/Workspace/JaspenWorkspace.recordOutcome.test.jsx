import React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';

import { Jaspen } from './JaspenClient';
import JaspenWorkspace from './JaspenWorkspace';
import { planBelongsToOption, resolvePlanOptionId } from './planOptionIdentity';

// Journey F6: the plan page offers recording an outcome for the option the plan
// belongs to, and only that option.

const mockPanel = jest.fn();

jest.mock('react-router-dom', () => ({
  Link: ({ children }) => <span>{children}</span>,
  useNavigate: () => jest.fn(),
  useParams: () => ({ threadId: 'thread-1', scorecardId: '__execution__' }),
  useSearchParams: () => [new URLSearchParams('idea=card-b')],
}));

jest.mock('react-grid-layout', () => {
  const Grid = ({ children }) => <div>{children}</div>;
  return { __esModule: true, default: Grid, WidthProvider: () => Grid };
});
jest.mock('react-markdown', () => ({ children }) => <>{children}</>);
jest.mock('remark-gfm', () => () => null);

jest.mock('./JaspenClient', () => ({
  Jaspen: {
    fetchBundle: jest.fn(),
    getScorecardForWorkspace: jest.fn(),
    getWorkspaceChat: jest.fn(),
    getAcceptedExposures: jest.fn(),
    getThreadWbs: jest.fn(),
    saveWorkspaceChat: jest.fn(),
    patchScorecardOverrides: jest.fn(),
    acceptExposure: jest.fn(),
    chat: jest.fn(),
    downloadWbsXlsx: jest.fn(),
  },
}));

jest.mock('./useExecutionPlanBuild', () => ({
  ExecutionPlanBuildFailure: () => null,
  useExecutionPlanBuild: () => ({
    generateExecutionPlan: jest.fn(),
    executionPlanDecisionDialog: null,
    executionPlanFailure: null,
  }),
}));
jest.mock('./RecordDecisionPanel', () => (props) => mockPanel(props));
jest.mock('./TradeoffView', () => () => null);
jest.mock('./DecisionConfidenceCard', () => () => null);
jest.mock('./DecisionImpactReport', () => () => null);
jest.mock('./RiskRegister', () => () => null);
jest.mock('./JaspenExecutionCanvas', () => () => null);
jest.mock('./scorecardPdf', () => ({ downloadRenderedWorkspacePdf: jest.fn() }));
jest.mock('./EmailResultsButton', () => {
  const MockReact = require('react');
  return MockReact.forwardRef(() => null);
});
jest.mock('../Sharing/ShareButton', () => () => null);
jest.mock('../Sharing/OnePagerReport', () => () => null);
jest.mock('./PmSyncPanel', () => () => null);

const cardA = { id: 'card-a', name: 'Option A', project_name: 'Option A', jaspen_score: 70 };
const cardB = { id: 'card-b', name: 'Option B', project_name: 'Option B', jaspen_score: 64 };
const tasks = [{ id: 't1', title: 'Kick off' }];

beforeEach(() => {
  localStorage.clear();
  jest.clearAllMocks();
  mockPanel.mockImplementation(() => <div data-testid="record-decision-panel" />);
  Jaspen.fetchBundle.mockResolvedValue({
    thread: { id: 'thread-1', name: 'Choice' },
    current_scorecard: cardA,
    baseline_scorecard: cardA,
    scorecard_snapshots: [cardA, cardB],
    peer_scorecards: [cardA, cardB],
  });
  Jaspen.getScorecardForWorkspace.mockResolvedValue(null);
  Jaspen.getWorkspaceChat.mockResolvedValue({ messages: [] });
  Jaspen.getAcceptedExposures.mockResolvedValue({ accepted_exposures: [] });
  Jaspen.saveWorkspaceChat.mockResolvedValue({});
});

async function settled() {
  await waitFor(() => expect(Jaspen.getThreadWbs).toHaveBeenCalledWith('thread-1', 'card-b'));
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
}

function planResponse(projectWbs, responseScorecardId = 'card-b') {
  return { scorecard_id: responseScorecardId, project_wbs: projectWbs };
}

it('offers outcome entry when the plan names its option only in decision_basis', async () => {
  Jaspen.getThreadWbs.mockResolvedValue(planResponse({
    name: 'Plan', tasks, decision_basis: { scorecard_id: 'card-b' },
  }));
  render(<JaspenWorkspace />);
  expect(await screen.findByTestId('record-decision-panel')).toBeInTheDocument();
  const props = mockPanel.mock.calls.at(-1)[0];
  expect(props.selectedAlternative).toBe('Option B');
  expect(props.scorecard.id).toBe('card-b');
  expect(Jaspen.getThreadWbs).toHaveBeenCalledWith('thread-1', 'card-b');
});

it('offers outcome entry when the plan names its option at the top level', async () => {
  Jaspen.getThreadWbs.mockResolvedValue(planResponse({ name: 'Plan', tasks, scorecard_id: 'card-b' }));
  render(<JaspenWorkspace />);

  expect(await screen.findByTestId('record-decision-panel')).toBeInTheDocument();
  expect(mockPanel.mock.calls.at(-1)[0].scorecard.id).toBe('card-b');
});

it('does not offer outcome entry for a plan that belongs to another option', async () => {
  Jaspen.getThreadWbs.mockResolvedValue(planResponse({
    name: 'Plan', tasks, decision_basis: { scorecard_id: 'card-a' },
  }));
  render(<JaspenWorkspace />);

  await settled();
  expect(screen.queryByTestId('record-decision-panel')).not.toBeInTheDocument();
  expect(mockPanel).not.toHaveBeenCalled();
});

it('does not offer outcome entry when the plan identities disagree', async () => {
  Jaspen.getThreadWbs.mockResolvedValue(planResponse({
    name: 'Plan', tasks, scorecard_id: 'card-b', decision_basis: { scorecard_id: 'card-a' },
  }));
  render(<JaspenWorkspace />);

  await settled();
  expect(screen.queryByTestId('record-decision-panel')).not.toBeInTheDocument();
  expect(mockPanel).not.toHaveBeenCalled();
});

it('does not offer outcome entry for a plan with no option identity', async () => {
  Jaspen.getThreadWbs.mockResolvedValue(planResponse({ name: 'Plan', tasks }));
  render(<JaspenWorkspace />);

  await settled();
  expect(screen.queryByTestId('record-decision-panel')).not.toBeInTheDocument();
  expect(mockPanel).not.toHaveBeenCalled();
});

describe('resolvePlanOptionId', () => {
  it.each([
    [{ scorecard_id: 'x' }, 'x'],
    [{ decision_basis: { scorecard_id: 'x' } }, 'x'],
    [{ scorecard_id: 'x', decision_basis: { scorecard_id: 'x' } }, 'x'],
    [{ scorecard_id: 'x', decision_basis: { scorecard_id: 'y' } }, null],
    [{ scorecard_id: ' ', decision_basis: null }, null],
    [{ decision_basis: 'card-x' }, null],
    [null, null],
  ])('resolves %j to %p', (plan, expected) => {
    expect(resolvePlanOptionId(plan)).toBe(expected);
  });

  it('matches the open option by id or analysis_id', () => {
    expect(planBelongsToOption({ decision_basis: { scorecard_id: 'a1' } }, { analysis_id: 'a1' })).toBe(true);
    expect(planBelongsToOption({ decision_basis: { scorecard_id: 'a1' } }, { id: 'a2' })).toBe(false);
    expect(planBelongsToOption({ scorecard_id: 'a1' }, null)).toBe(false);
  });
});
