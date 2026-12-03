import React, { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import PmSyncPanel from './PmSyncPanel';
import { Jaspen } from './JaspenClient';

jest.mock('./JaspenClient', () => ({ Jaspen: {
  listPmSyncBindings: jest.fn(), listJiraProjects: jest.fn(), listSmartsheetSheets: jest.fn(), previewPmSync: jest.fn(),
  createPmSyncBinding: jest.fn(), syncPmBinding: jest.fn(), updatePmSyncBinding: jest.fn(),
  recreateMissingPmLinks: jest.fn(), unlinkPmBinding: jest.fn(), resumePmBinding: jest.fn(),
  getPmSyncBinding: jest.fn(), testJiraConnection: jest.fn(), connectJira: jest.fn(), createJiraProject: jest.fn(),
} }));

beforeEach(() => {
  jest.clearAllMocks();
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [] });
  Jaspen.listJiraProjects.mockResolvedValue({
    projects: [{ key: 'JST', name: 'Jaspen Test' }],
    connection: { base_url:'https://example.atlassian.net', email:'user@example.com', has_api_token:true },
  });
  Jaspen.listSmartsheetSheets.mockResolvedValue({
    sheets: [{ id: 'sheet-1', name: 'Delivery Plan' }],
  });
  Jaspen.previewPmSync.mockResolvedValue({ preview: {
    epics: 1, issues: 4, dependencies: 3, unmapped_owners: 1, tasks_without_start_date: 2,
    structure: "Creates epic 'Denver Water Pump Station — RFP Pursuit and Submission WBS' with 4 tasks, 3 'Blocks' links.",
  } });
  Jaspen.syncPmBinding.mockResolvedValue({ result: { binding: { id:'bind-1', status:'active', mode:'two_way' } }, logs:[] });
  Jaspen.updatePmSyncBinding.mockResolvedValue({ binding: { id:'bind-1', status:'active', mode:'two_way' } });
  Jaspen.getPmSyncBinding.mockResolvedValue({ logs:[] });
});

it('defaults to two-way and most-recent-wins after an explicit Jira destination', async () => {
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  expect(await screen.findByRole('dialog', { name: /set up execution plan sync/i })).toBeInTheDocument();
  expect(Jaspen.listJiraProjects).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: /Smartsheet/i })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: /Jira/i }));
  expect(await screen.findByText(/Creates epic 'Denver Water Pump Station — RFP Pursuit and Submission WBS' with 4 tasks, 3 'Blocks' links/)).toBeInTheDocument();
  expect(screen.getByText(/2 tasks have no start date and won't appear on Jira's timeline/)).toBeInTheDocument();
  const send = screen.getByRole('button', { name: /Link project/i });
  expect(send).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Destination project'), { target: { value: 'JST' } });
  expect(screen.getByRole('checkbox', { name: /Two-way sync/i })).toBeChecked();
  expect(send).toBeEnabled();
});

it('creates an exact per-plan Smartsheet binding without Jira-only hierarchy options', async () => {
  Jaspen.listSmartsheetSheets.mockResolvedValue({
    sheets: [{ id: 'sheet-1', key: 'sheet-1', name: 'Delivery Plan' }],
    connection: { sheet_id: '', has_api_token: true },
  });
  Jaspen.createPmSyncBinding.mockResolvedValue({
    binding: { id: 'bind-sheet', status: 'active', connector_id: 'smartsheet_sync', mode: 'two_way' },
    result: { success: true, errors: [] },
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  fireEvent.click(screen.getByRole('button', { name: /Smartsheet/i }));
  expect(await screen.findByRole('option', { name: /Delivery Plan/ })).toBeInTheDocument();
  expect(screen.queryByRole('checkbox', { name: /Group tasks under epics/i })).not.toBeInTheDocument();
  const linkSheet = screen.getByRole('button', { name: /Link sheet/i });
  expect(linkSheet).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Destination sheet'), { target: { value: 'sheet-1' } });
  fireEvent.click(linkSheet);
  await waitFor(() => expect(Jaspen.createPmSyncBinding).toHaveBeenCalledWith(expect.objectContaining({
    thread_id: 'thread-1',
    plan_key: 'score-1',
    connector_id: 'smartsheet_sync',
    external_container_id: 'sheet-1',
    config: { group_under_epics: false },
  })));
});

it('sends the explicit choices and shows durable synced controls', async () => {
  Jaspen.createPmSyncBinding.mockResolvedValue({
    binding: { id: 'bind-1', status: 'active', external_container_url: 'https://example.atlassian.net/browse/JST' },
    result: { success: true, errors: [] },
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  fireEvent.click(screen.getByRole('button', { name: /Jira/i }));
  await screen.findByRole('option', { name: /JST · Jaspen Test/ });
  fireEvent.change(screen.getByLabelText('Destination project'), { target: { value: 'JST' } });
  expect(screen.getByRole('checkbox', { name: /Two-way sync/i })).toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: /Jaspen wins/i }));
  fireEvent.click(screen.getByRole('button', { name: /Link project/i }));
  await waitFor(() => expect(Jaspen.createPmSyncBinding).toHaveBeenCalledWith(expect.objectContaining({
    thread_id: 'thread-1', plan_key: 'score-1', external_container_id: 'JST',
    mode: 'two_way', conflict_policy: 'prefer_jaspen',
  })));
  expect(await screen.findByText(/Synced with Jira/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Sync now/i })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /View in Jira/i })).toHaveAttribute('href', 'https://example.atlassian.net/browse/JST');
});

it('tests credentials before saving them', async () => {
  Jaspen.listJiraProjects.mockRejectedValueOnce(new Error('Jira is not connected'));
  Jaspen.testJiraConnection.mockResolvedValue({ ok: true });
  Jaspen.connectJira.mockResolvedValue({ success: true });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  expect(Jaspen.listJiraProjects).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /Jira/i }));
  await screen.findByLabelText('Jira site URL');
  expect(screen.getByRole('status')).toHaveTextContent(/Connect Jira to choose or create a project/);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByLabelText('Jira site URL')).toHaveStyle({ borderRadius: '8px', padding: '10px 11px' });
  fireEvent.change(screen.getByLabelText('Jira site URL'), { target:{ value:'https://example.atlassian.net' } });
  fireEvent.change(screen.getByLabelText('Jira email'), { target:{ value:'user@example.com' } });
  fireEvent.change(screen.getByLabelText('Jira API token'), { target:{ value:'secret' } });
  fireEvent.click(screen.getByRole('button', { name:'Test connection' }));
  await waitFor(() => expect(Jaspen.testJiraConnection).toHaveBeenCalled());
  expect(Jaspen.connectJira).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByRole('button', { name:'Save and continue' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name:'Save and continue' }));
  await waitFor(() => expect(Jaspen.connectJira).toHaveBeenCalled());
});

it('shows the saved account and lets the user replace it', async () => {
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  fireEvent.click(screen.getByRole('button', { name: /Jira Connect/i }));
  expect(await screen.findByText(/Using Jira: https:\/\/example.atlassian.net · user@example.com/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Use a different account/i }));
  expect(screen.getByLabelText('Jira site URL')).toHaveValue('https://example.atlassian.net');
  expect(screen.getByLabelText('Jira email')).toHaveValue('user@example.com');
  expect(screen.getByLabelText('Jira API token')).toHaveValue('');
});

it('turns a revoked saved token into an explained prefilled reconnect form', async () => {
  const error = Object.assign(new Error('raw provider failure'), {
    status: 401,
    data: {
      code: 'JIRA_RECONNECT_REQUIRED',
      error: 'Your saved Jira connection no longer works. Enter a new API token to continue.',
      connection: { base_url:'https://old.atlassian.net', email:'old@example.com', has_api_token:true },
    },
  });
  Jaspen.listJiraProjects.mockRejectedValueOnce(error);
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  fireEvent.click(screen.getByRole('button', { name: /Jira Connect/i }));
  expect(await screen.findByRole('status')).toHaveTextContent('Your saved Jira connection no longer works');
  expect(screen.getByLabelText('Jira site URL')).toHaveValue('https://old.atlassian.net');
  expect(screen.getByLabelText('Jira email')).toHaveValue('old@example.com');
  expect(screen.queryByText(/raw provider failure/i)).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Destination project')).not.toBeInTheDocument();
});

it('separates existing and new projects, suggests a key, and blocks token-shaped keys', async () => {
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(screen.getByRole('checkbox', { name: /Sync execution plan/i }));
  fireEvent.click(screen.getByRole('button', { name: /Jira Connect/i }));
  await screen.findByRole('button', { name: /Create new/i });
  fireEvent.click(screen.getByRole('button', { name: /Create new/i }));
  expect(screen.getByRole('checkbox', { name: /Group tasks under epics/i })).not.toBeChecked();
  expect(screen.queryByLabelText('Destination project')).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Project name'), { target:{ value:'Jaspen Production Test' } });
  expect(screen.getByLabelText('Project key (e.g. JPT)')).toHaveValue('JPT');
  expect(screen.getByText(/Short code used in issue IDs, e.g. JPT-12/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Project key (e.g. JPT)'), { target:{ value:'ATATT-secret-token' } });
  expect(screen.getByText(/That looks like an API token/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name:'Create project' })).toBeDisabled();
  expect(Jaspen.createJiraProject).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: /Choose existing/i }));
  expect(screen.getByRole('checkbox', { name: /Group tasks under epics/i })).toBeChecked();
});

it('shows reconnect Jira and persists the repaired binding after replacing credentials', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-1', status:'reconnect_required', mode:'two_way',
  }] });
  const error = Object.assign(new Error('HTTP 401'), {
    status:401,
    data:{ code:'JIRA_RECONNECT_REQUIRED', connection:{
      base_url:'https://old.atlassian.net', email:'old@example.com', has_api_token:true,
    } },
  });
  Jaspen.listJiraProjects.mockRejectedValueOnce(error);
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  const reconnect = await screen.findByRole('button', { name:'Reconnect Jira' });
  fireEvent.click(reconnect);
  expect(await screen.findByLabelText('Jira site URL')).toHaveValue('https://old.atlassian.net');
  expect(screen.getByLabelText('Jira email')).toHaveValue('old@example.com');
  expect(Jaspen.syncPmBinding).not.toHaveBeenCalled();
  Jaspen.testJiraConnection.mockResolvedValue({ ok:true });
  Jaspen.connectJira.mockResolvedValue({
    success:true, base_url:'https://old.atlassian.net', email:'old@example.com', has_api_token:true,
  });
  fireEvent.change(screen.getByLabelText('Jira API token'), { target:{ value:'replacement-token' } });
  fireEvent.click(screen.getByRole('button', { name:'Test connection' }));
  await waitFor(() => expect(screen.getByRole('button', { name:'Save and continue' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name:'Save and continue' }));
  await waitFor(() => expect(Jaspen.connectJira).toHaveBeenCalledWith(expect.objectContaining({
    jira_api_token:'replacement-token',
  })));
  await waitFor(() => expect(Jaspen.updatePmSyncBinding).toHaveBeenCalledWith('bind-1', { status:'active' }));
});

it('closing tool selection leaves sync off and never checks a connector', async () => {
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  const toggle = screen.getByRole('checkbox', { name: /Sync execution plan/i });
  expect(toggle).not.toBeChecked();
  fireEvent.click(toggle);
  expect(await screen.findByText(/Choose where this plan should stay in sync/i)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(toggle).not.toBeChecked();
  expect(Jaspen.listJiraProjects).not.toHaveBeenCalled();
  expect(Jaspen.previewPmSync).not.toHaveBeenCalled();
});

it('refreshes the rendered plan after sync-on-open pulls Jira changes', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id: 'bind-1', status: 'active', mode: 'two_way',
  }] });
  Jaspen.syncPmBinding.mockResolvedValue({
    result: {
      binding: { id: 'bind-1', status: 'active', mode: 'two_way' },
      pulled: 2, deleted: 0,
    },
    logs: [],
  });

  function Harness() {
    const [task, setTask] = useState({ status: 'To Do', due_date: '2026-11-20' });
    return <>
      <div>{task.status} · {task.due_date}</div>
      <PmSyncPanel
        threadId="thread-1"
        planKey="score-1"
        taskCount={1}
        onPlanUpdated={() => setTask({ status: 'Done', due_date: '2026-11-25' })}
      />
    </>;
  }

  render(<Harness />);
  expect(screen.getByText(/To Do · 2026-11-20/)).toBeInTheDocument();
  expect(await screen.findByText(/Done · 2026-11-25/)).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('Updated from Jira: 2 changes');
});

it('shows the Jira default-assignee note once in sync history', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id: 'bind-1', status: 'active', mode: 'two_way',
  }] });
  Jaspen.syncPmBinding.mockResolvedValue({
    result: { binding: { id: 'bind-1', status: 'active', mode: 'two_way' }, pulled: 0, deleted: 0 },
    logs: [{ id:'log-1', status:'success', items_synced:9, created_at:'2026-10-14T12:00:00Z', sync_metadata:{
      notes:['Jira assigns new issues to Lydia Bailey by default; Jaspen kept its own owners'],
    } }],
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={9} />);
  fireEvent.click(await screen.findByText('Sync history'));
  expect(screen.getByText('Jira assigns new issues to Lydia Bailey by default; Jaspen kept its own owners')).toBeInTheDocument();
});

describe('Last sync summary', () => {
  const renderWithLogs = (logs) => {
    Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
      id: 'bind-1', status: 'paused', mode: 'two_way',
    }] });
    Jaspen.getPmSyncBinding.mockResolvedValue({ logs });
    render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  };

  it('adds passes from the latest sync action and uses the singular label', async () => {
    renderWithLogs([
      { id: 'log-2', status: 'success', items_synced: 0, created_at: '2026-10-20T17:13:51Z', sync_metadata: {} },
      { id: 'log-1', status: 'success', items_synced: 1, created_at: '2026-10-20T17:13:39Z', sync_metadata: {} },
    ]);

    expect(await screen.findByText('Last sync: Synced · 1 change')).toBeInTheDocument();
  });

  it('shows the worst status from the latest sync action', async () => {
    renderWithLogs([
      { id: 'log-2', status: 'failed', items_synced: 0, created_at: '2026-10-20T17:13:51Z', sync_metadata: {} },
      { id: 'log-1', status: 'success', items_synced: 1, created_at: '2026-10-20T17:13:39Z', sync_metadata: {} },
    ]);

    expect(await screen.findByText('Last sync: Failed · 1 change')).toBeInTheDocument();
  });

  it('never pulls changes from an older sync action', async () => {
    renderWithLogs([
      { id: 'log-2', status: 'success', items_synced: 0, created_at: '2026-10-20T17:13:51Z', sync_metadata: {} },
      { id: 'log-1', status: 'success', items_synced: 4, created_at: '2026-10-20T17:12:50Z', sync_metadata: {} },
    ]);

    expect(await screen.findByText('Last sync: Synced · 0 changes')).toBeInTheDocument();
  });

  it('uses the plural label for multiple changes', async () => {
    renderWithLogs([
      { id: 'log-1', status: 'success', items_synced: 2, created_at: '2026-10-20T17:13:51Z', sync_metadata: {} },
    ]);

    expect(await screen.findByText('Last sync: Synced · 2 changes')).toBeInTheDocument();
  });
});

it('shows the personal sync owner directly under sync status', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-owner', status:'active', mode:'two_way',
    sync_owner:{ name:'Lydia Bailey', email:'lydia@example.com', available:true },
  }] });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  expect(await screen.findByText('Synced by Lydia Bailey with their Jira account')).toBeInTheDocument();
});

it('shows the approved authorization and departed-owner warnings', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-expired', status:'reconnect_required', mode:'two_way',
    sync_warning_code:'authorization_expired',
    sync_owner:{ name:'Avery', available:true },
  }] });
  const { unmount } = render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Jira needs to be reconnected by Avery before this plan can sync.'
  );
  unmount();

  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-left', status:'paused', mode:'two_way',
    pause_reason:'sync_owner_left_organization',
    sync_owner:{ name:'Former teammate', available:true },
  }] });
  render(<PmSyncPanel threadId="thread-2" planKey="score-2" taskCount={3} />);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Sync is paused because the person who connected Jira no longer has access.'
  );
});

it('shows the approved read-only owner pause and keeps the departed-owner sentence', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-read-only', status:'paused', mode:'two_way',
    pause_reason:'sync_owner_read_only', sync_warning_code:'sync_owner_read_only',
    sync_owner:{ name:'Avery', available:true },
  }] });
  const { unmount } = render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Jira sync is paused because the person who connected it no longer has permission to make changes to this project.'
  );
  unmount();

  for (const reason of ['sync_owner_left_organization', 'sync_owner_unavailable']) {
    Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
      id:`bind-${reason}`, status:'paused', mode:'two_way', pause_reason:reason,
      sync_owner:{ name:'Former teammate', available:true },
    }] });
    const view = render(<PmSyncPanel threadId={`thread-${reason}`} planKey="score-2" taskCount={3} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Sync is paused because the person who connected Jira no longer has access.');
    view.unmount();
  }
});

const pausedError = (reason) => Object.assign(new Error('This Jira sync is paused.'), {
  status: 409,
  data: { error:'This Jira sync is paused.', code:'PM_SYNC_PAUSED', pause_reason:reason, binding:{
    id:'bind-1', status:'paused', mode:'two_way', pause_reason:reason, sync_warning_code:reason,
    sync_owner:{ name:'Avery', available:true },
  } },
});

it('shows the approved sentence, never the reason code, when a sync is refused as paused', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-1', status:'active', mode:'two_way', sync_owner:{ name:'Avery', available:true },
  }] });
  Jaspen.syncPmBinding.mockRejectedValue(pausedError('sync_owner_read_only'));
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);

  expect(await screen.findByText('Jira sync is paused because the person who connected it no longer has permission to make changes to this project.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name:/Sync now/i }));
  await waitFor(() => expect(Jaspen.syncPmBinding).toHaveBeenCalledTimes(2));
  const alerts = screen.getAllByRole('alert').map((node) => node.textContent);
  expect(alerts).toEqual(['Jira sync is paused because the person who connected it no longer has permission to make changes to this project.']);
  expect(screen.queryByText(/sync_owner_read_only/)).not.toBeInTheDocument();
  expect(screen.queryByText('This Jira sync is paused.')).not.toBeInTheDocument();
});

it('offers an explicit Resume that the owner must choose', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-1', status:'paused', mode:'two_way', pause_reason:'sync_owner_read_only',
    sync_warning_code:'sync_owner_read_only', sync_owner:{ name:'Avery', available:true },
  }] });
  Jaspen.resumePmBinding.mockRejectedValueOnce(pausedError('sync_owner_read_only'));
  Jaspen.resumePmBinding.mockResolvedValueOnce({ binding:{ id:'bind-1', status:'active', mode:'two_way',
    sync_owner:{ name:'Avery', available:true } }, logs:[] });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);

  fireEvent.click(await screen.findByRole('button', { name:'Resume sync' }));
  await waitFor(() => expect(Jaspen.resumePmBinding).toHaveBeenCalledWith('bind-1'));
  expect(screen.getAllByRole('alert').map((node) => node.textContent)).toEqual(['Jira sync is paused because the person who connected it no longer has permission to make changes to this project.']);
  expect(Jaspen.syncPmBinding).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByRole('button', { name:'Resume sync' })).not.toBeDisabled());

  fireEvent.click(screen.getByRole('button', { name:'Resume sync' }));
  await waitFor(() => expect(screen.queryByRole('button', { name:'Resume sync' })).not.toBeInTheDocument());
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(Jaspen.resumePmBinding).toHaveBeenCalledTimes(2);
});

it('reconnecting while still read-only keeps the pause and shows its approved sentence', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-1', status:'paused', mode:'two_way', pause_reason:'credential_disconnected',
    sync_warning_code:'credential_disconnected', sync_owner:{ name:'Avery', available:true },
  }] });
  Jaspen.testJiraConnection.mockResolvedValue({ ok:true });
  Jaspen.connectJira.mockResolvedValue({ success:true, base_url:'https://acme.atlassian.net' });
  Jaspen.updatePmSyncBinding.mockRejectedValueOnce(pausedError('sync_owner_read_only'));
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);

  fireEvent.click(await screen.findByRole('button', { name:/Reconnect Jira/i }));
  fireEvent.change(await screen.findByLabelText('Jira site URL'), { target:{ value:'https://acme.atlassian.net' } });
  fireEvent.change(screen.getByLabelText('Jira email'), { target:{ value:'avery@acme.test' } });
  fireEvent.change(screen.getByLabelText('Jira API token'), { target:{ value:'new-token' } });
  fireEvent.click(screen.getByRole('button', { name:'Test connection' }));
  await waitFor(() => expect(screen.getByRole('button', { name:'Save and continue' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name:'Save and continue' }));

  await waitFor(() => expect(Jaspen.updatePmSyncBinding).toHaveBeenCalledWith('bind-1', { status:'active' }));
  expect(await screen.findByText('Jira sync is paused because the person who connected it no longer has permission to make changes to this project.')).toBeInTheDocument();
  expect(screen.getAllByRole('alert').map((node) => node.textContent)).toEqual(['Jira sync is paused because the person who connected it no longer has permission to make changes to this project.']);
  expect(screen.getByRole('button', { name:'Resume sync' })).toBeInTheDocument();
  expect(Jaspen.syncPmBinding).not.toHaveBeenCalled();
});

it('does not offer Resume for a disconnected credential; reconnect stays the path', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValueOnce({ bindings: [{
    id:'bind-1', status:'paused', mode:'two_way', pause_reason:'credential_disconnected',
    sync_warning_code:'credential_disconnected', sync_owner:{ name:'Avery', available:true },
  }] });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);

  expect(await screen.findByRole('button', { name:/Reconnect Jira/i })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name:'Resume sync' })).not.toBeInTheDocument();
});

it('explains missing Jira issues and offers recreate or unlink without retry advice', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-missing', status:'links_missing', mode:'two_way', external_container_id:'JST',
    config:{ missing_issue_count:2 }, sync_warning_code:'links_missing',
  }] });
  Jaspen.recreateMissingPmLinks.mockResolvedValue({
    binding:{ id:'bind-missing', status:'active', mode:'two_way', external_container_id:'JST', config:{} },
    result:{ binding:{ id:'bind-missing', status:'active', mode:'two_way', external_container_id:'JST', config:{} }, errors:[] }, logs:[],
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('2 linked Jira issues no longer exist in JST.');
  expect(screen.getByText(/Issues missing in Jira/)).toBeInTheDocument();
  expect(screen.queryByText(/links_missing/)).not.toBeInTheDocument();
  expect(screen.queryByText(/retry or reconnect/i)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name:'Sync now' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name:'Recreate in JST' }));
  await waitFor(() => expect(Jaspen.recreateMissingPmLinks).toHaveBeenCalledWith('bind-missing'));
});

it('uses singular grammar for one missing Jira issue', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-missing', status:'links_missing', mode:'two_way', external_container_id:'JST',
    config:{ missing_issue_count:1 }, sync_warning_code:'links_missing',
  }] });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('1 linked Jira issue no longer exists in JST.');
});

it('does not report missing issues as updates from Jira', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-1', status:'active', mode:'two_way', external_container_id:'JST', config:{},
  }] });
  Jaspen.syncPmBinding.mockResolvedValue({
    result:{
      binding:{ id:'bind-1', status:'links_missing', mode:'two_way', external_container_id:'JST',
        config:{ missing_issue_count:16 }, sync_warning_code:'links_missing' },
      pulled:0, deleted:16,
    },
    logs:[{ id:'log-1', status:'success', items_synced:0, created_at:'2026-10-20T12:00:00Z', sync_metadata:{} }],
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={16} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('16 linked Jira issues no longer exist in JST.');
  expect(screen.queryByText(/Updated from Jira:/)).not.toBeInTheDocument();
  expect(screen.getByText(/Last sync: Synced · 0 changes/)).toBeInTheDocument();
});

it('reports only live Jira updates when missing and live issues are mixed', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-1', status:'active', mode:'two_way', external_container_id:'JST', config:{},
  }] });
  Jaspen.syncPmBinding.mockResolvedValue({
    result:{
      binding:{ id:'bind-1', status:'links_missing', mode:'two_way', external_container_id:'JST',
        config:{ missing_issue_count:15 }, sync_warning_code:'links_missing' },
      pulled:1, deleted:15,
    }, logs:[],
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={16} onPlanUpdated={jest.fn()} />);
  expect(await screen.findByRole('status')).toHaveTextContent('Updated from Jira: 1 change');
  expect(screen.queryByText('Updated from Jira: 16 changes')).not.toBeInTheDocument();
});

it('unlinks a missing-issue binding while keeping sync history visible', async () => {
  Jaspen.listPmSyncBindings.mockResolvedValue({ bindings: [{
    id:'bind-missing', status:'links_missing', mode:'two_way', external_container_id:'JST',
    config:{ missing_issue_count:1 }, sync_warning_code:'links_missing',
  }] });
  Jaspen.getPmSyncBinding.mockResolvedValue({ logs:[{
    id:'log-1', status:'success', items_synced:3, created_at:'2026-10-20T12:00:00Z', sync_metadata:{},
  }] });
  Jaspen.unlinkPmBinding.mockResolvedValue({
    binding:{ id:'bind-missing', status:'disconnected', mode:'two_way', external_container_id:'JST', config:{} },
    logs:[{ id:'log-1', status:'success', items_synced:3, created_at:'2026-10-20T12:00:00Z', sync_metadata:{} }],
  });
  render(<PmSyncPanel threadId="thread-1" planKey="score-1" taskCount={3} />);
  fireEvent.click(await screen.findByRole('button', { name:'Unlink this plan' }));
  await waitFor(() => expect(Jaspen.unlinkPmBinding).toHaveBeenCalledWith('bind-missing'));
  expect(screen.getByText('Sync history')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name:'Sync now' })).not.toBeInTheDocument();
});
