// ============================================================================
// File: src/lib/JaspenClient.jsx
// Purpose: Robust client incl. scenarios, unified chat, and stable session SID
//          + NEW endpoints: analyses, scenarios (CRUD), bundle
//          (keeps legacy shapes; falls back where needed)
// ============================================================================

import { API_BASE } from '../../config/apiBase';
import { AUTH_EVENTS, buildAuthHeaders } from '../../shared/auth/http';

// 409 is deliberately absent: a revision conflict must NEVER be retried. Doing
// so would resend the caller's stale body against a newer server state, which
// is the exact overwrite the revision model exists to prevent.
const RETRYABLE_STATUS_CODES = new Set([408, 425, 429, 500, 502, 503, 504]);
const RETRY_BACKOFF_MS = [1000, 2000, 4000];
let lastCreditsExhaustedNoticeAt = 0;

// ── Thread revision registry ────────────────────────────────────────────────
//
// The last revision this client observed for each thread. Populated whenever a
// thread is read and refreshed from every accepted write, then attached to
// PATCH /threads/<id> as `base_revision` so the server can refuse a write that
// is based on a version someone else has already replaced.
//
// A module-level map rather than React state on purpose: the value is a
// property of the server row, not of any one component's view, and several
// unrelated surfaces (the workspace, Projects, the rename modal) mutate the
// same thread. Threading it through component state would mean redesigning
// state management, which this phase explicitly does not do.
const threadRevisions = new Map();
const scenarioUpdatedAt = new Map();
const planUpdatedAt = new Map();
const planWriteQueues = new Map();
const scenarioWriteQueues = new Map();

function enqueueObjectWrite(queues, key, write) {
  const previous = queues.get(key) || Promise.resolve();
  const pending = previous.catch(() => undefined).then(write);
  queues.set(key, pending);
  const cleanup = () => {
    if (queues.get(key) === pending) queues.delete(key);
  };
  pending.then(cleanup, cleanup);
  return pending;
}

function planBasisKey(threadId, scorecardId = null) {
  return `${String(threadId || '').trim()}:${String(scorecardId || '').trim() || '__active__'}`;
}

function rememberPlanBasis(threadId, scorecardId, updatedAt) {
  const id = String(threadId || '').trim();
  const basis = String(updatedAt || '').trim();
  if (!id || !basis) return;
  planUpdatedAt.set(planBasisKey(id, scorecardId), basis);
}

function capturePlanBasis(threadId, payload, scorecardId = null) {
  const plan = payload?.project_wbs || payload?.wbs || null;
  const resolvedScorecardId = scorecardId || payload?.scorecard_id || plan?.scorecard_id || null;
  rememberPlanBasis(threadId, resolvedScorecardId, plan?.updated_at || payload?.updated_at);
  return payload;
}

function withPlanBasis(threadId, scorecardId, body = {}) {
  const plan = body?.project_wbs && typeof body.project_wbs === 'object' ? body.project_wbs : null;
  const resolvedScorecardId = scorecardId || body?.scorecard_id || plan?.scorecard_id || null;
  const rememberedBasis = planUpdatedAt.get(planBasisKey(threadId, resolvedScorecardId)) || '';
  const editorBasis = String(plan?.updated_at || '').trim();
  const basis = editorBasis > rememberedBasis ? editorBasis : rememberedBasis;
  return basis ? { ...body, expected_updated_at: basis } : { ...body };
}

function enqueuePlanWrite(threadId, scorecardId, body, write) {
  const plan = body?.project_wbs && typeof body.project_wbs === 'object' ? body.project_wbs : null;
  const resolvedScorecardId = scorecardId || body?.scorecard_id || plan?.scorecard_id || null;
  return enqueueObjectWrite(
    planWriteQueues,
    planBasisKey(threadId, resolvedScorecardId),
    () => write(withPlanBasis(threadId, resolvedScorecardId, body)),
  );
}

function rememberScenarioBasis(scenarioId, updatedAt) {
  const id = String(scenarioId || '').trim();
  const basis = String(updatedAt || '').trim();
  if (id && basis) scenarioUpdatedAt.set(id, basis);
}

function captureScenarioBasis(scenarioId, payload) {
  const scenario = payload?.scenario && !payload?.scenario?.scorecard ? payload.scenario : payload;
  rememberScenarioBasis(
    scenarioId || scenario?.scenario_id || payload?.scenario_id,
    scenario?.updated_at || payload?.scenario_updated_at || payload?.updated_at,
  );
  return payload;
}

function withScenarioBasis(scenarioId, body = {}) {
  const basis = scenarioUpdatedAt.get(String(scenarioId || '').trim())
    || body?.expected_updated_at;
  return basis ? { ...body, expected_updated_at: basis } : { ...body };
}

function enqueueScenarioWrite(scenarioId, body, write) {
  const key = String(scenarioId || '').trim();
  return enqueueObjectWrite(
    scenarioWriteQueues,
    key,
    () => write(withScenarioBasis(scenarioId, body)),
  );
}

export function rememberThreadRevision(threadId, revision) {
  const id = String(threadId || '').trim();
  const value = Number(revision);
  if (!id || !Number.isFinite(value)) return;
  threadRevisions.set(id, value);
}

export function getThreadRevision(threadId) {
  const id = String(threadId || '').trim();
  return id && threadRevisions.has(id) ? threadRevisions.get(id) : null;
}

export function forgetThreadRevision(threadId) {
  threadRevisions.delete(String(threadId || '').trim());
}

/** True when an error from this client is a revision conflict. */
export function isRevisionConflict(error) {
  return Boolean(error) && (error.status === 409 || error?.data?.code === 'revision_conflict');
}

export function isInvalidTaskDate(error) {
  return Boolean(error) && error?.data?.code === 'invalid_task_date';
}

export const REVISION_CONFLICT_MESSAGE =
  "This project had newer changes. The latest saved version is shown. Your change wasn't saved.";

/** Record whatever revision a server payload carries, wherever it sits. */
function captureRevision(threadId, payload) {
  if (!payload || typeof payload !== 'object') return payload;
  const candidate =
    payload?.thread?.revision ??
    payload?.session?.revision ??
    payload?.revision;
  const id = threadId
    || payload?.thread?.id
    || payload?.thread?.session_id
    || payload?.session?.session_id;
  rememberThreadRevision(id, candidate);
  return payload;
}

export const endpoints = {
  // AI Agent endpoints (NEW)
  convoStart:     `${API_BASE}/api/v1/ai-agent/conversation/start`,
  convoNext:      `${API_BASE}/api/v1/ai-agent/conversation/continue`,
  readinessSpec:  `${API_BASE}/api/v1/ai-agent/readiness/spec`,
  readinessAudit: (threadId) => `${API_BASE}/api/v1/ai-agent/readiness/audit?thread_id=${encodeURIComponent(threadId)}`,
  
  // Threads
  getThread:      (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}`,
  updateThread:   (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}`,
  deleteThread:   (threadId, { hard = false } = {}) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}${hard ? '?hard=1' : ''}`,
  purgeThread:    (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/purge`,
  restoreThread:  (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/restore`,
  sweepPurge:     `${API_BASE}/api/v1/ai-agent/threads/sweep-purge`,
  appendMessages: (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/messages`,
  messageFeedback: (threadId, messageIndex) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageIndex)}/feedback`,
  approveRubric: (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/rubric/approve`,
  regenerate: `${API_BASE}/api/v1/ai-agent/conversation/regenerate`,
  undoMutations: `${API_BASE}/api/v1/ai-agent/conversation/undo-mutations`,
  
  // Analyses
  listAnalyses:   (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/analyses`,

  // Session uploads (server-side storage so files stay downloadable from anywhere)
  persistUpload:  `${API_BASE}/api/v1/ai-agent/uploads`,
  downloadUpload: (fileId) => `${API_BASE}/api/v1/ai-agent/attachments/${encodeURIComponent(fileId)}/download`,
  
  // Main Jaspen agent
  chat:       `${API_BASE}/api/v1/ai-agent/conversation/continue`,

  // PROMPT ALIGNMENT: Endpoint for beginning a project from a scorecard
  beginProject: `${API_BASE}/api/v1/projects/generate/ai`,
  
  // KEEP OLD ENDPOINTS for backward compat during migration
  threadBundle:   (threadId, msg = 50, scn = 50 ) =>
    `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/bundle?msg_limit=${msg}&scn_limit=${scn}`,
  scorecardOverrides: (threadId, scorecardId) =>
    `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/scorecards/${encodeURIComponent(scorecardId)}/overrides`,
  scorecardForWorkspace: (threadId, scorecardId) =>
    `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/scorecards/${encodeURIComponent(scorecardId)}`,
  threadWbs: (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/wbs`,
  scenario:   `${API_BASE}/api/v1/ai-agent/scenario`,

  // Scenario CRUD
  createScenario:   (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/scenarios`,
  listScenarios:    (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/scenarios`,
  getLevers:        (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/levers`,
  updateScenario:   (scenarioId, threadId) => `${API_BASE}/api/v1/strategy/scenarios/${encodeURIComponent(scenarioId)}?thread_id=${encodeURIComponent(threadId)}`,
  applyScenario:    (scenarioId, threadId) => `${API_BASE}/api/v1/strategy/scenarios/${encodeURIComponent(scenarioId)}/apply?thread_id=${encodeURIComponent(threadId)}`,
  adoptScenario:    (scenarioId, threadId) => `${API_BASE}/api/v1/strategy/scenarios/${encodeURIComponent(scenarioId)}/adopt${threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ''}`,
  aiScenario:       (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/ai-scenario`,
  aiWbs:            (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/ai-wbs`,
  aiWbsJob:         (threadId, jobId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/ai-wbs/jobs/${encodeURIComponent(jobId)}`,
  scoreNext:        (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/score-next`,
  scoreBatch:       (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/score-batch`,
  threadWbs:        (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/wbs`,
  threadWbsStartDate: (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/wbs/start-date`,
  workspaceChat:    (threadId, artifactId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/workspace-chat/${encodeURIComponent(artifactId)}`,
  scorecardSnapshot: (threadId, snapshotId) =>
    `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/scorecard-snapshots/${encodeURIComponent(snapshotId)}`,
  exportScorecardPdf: (threadId, scorecardId = '') =>
    `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/scorecard/pdf${scorecardId ? `?scorecard_id=${encodeURIComponent(scorecardId)}` : ''}`,
  exportScorecardPptx: (threadId, scorecardId = '') =>
    `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/scorecard/pptx${scorecardId ? `?scorecard_id=${encodeURIComponent(scorecardId)}` : ''}`,
  exportWbsCsv:      (threadId, scorecardId = '') =>
    `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/wbs/csv${scorecardId ? `?scorecard_id=${encodeURIComponent(scorecardId)}` : ''}`,
  exportWbsXlsx:     (threadId, scorecardId = '') =>
    `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/wbs/xlsx${scorecardId ? `?scorecard_id=${encodeURIComponent(scorecardId)}` : ''}`,
  exportConversationMarkdown: (threadId) => `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/conversation/markdown`,
  exportConversationPdf: (threadId) => `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/conversation/pdf`,
  emailAssetRecipient: `${API_BASE}/api/v1/email-assets/recipient`,
  requestEmailAssets: (threadId) => `${API_BASE}/api/v1/email-assets/threads/${encodeURIComponent(threadId)}`,
  emailAssetStatus: (deliveryId) => `${API_BASE}/api/v1/email-assets/${encodeURIComponent(deliveryId)}`,
  scorecardAssistant: (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/scorecard-assistant`,
  acceptedExposures: (threadId) => `${API_BASE}/api/v1/decision-records/from-thread/${encodeURIComponent(threadId)}/accepted-exposures`,
  executionAssistant: (threadId) => `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/execution-assistant`,
  appendMessages:     (threadId) => `${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}/messages`,
  batchIdeasUpload: `${API_BASE}/api/v1/ai-agent/batch-ideas/upload`,
  batchIdeasById:   (batchId) => `${API_BASE}/api/v1/ai-agent/batch-ideas/${encodeURIComponent(batchId)}`,
  batchIdeasRank:   (batchId) => `${API_BASE}/api/v1/ai-agent/batch-ideas/${encodeURIComponent(batchId)}/rank`,
  batchIdeaClarify: (batchId, ideaId) => `${API_BASE}/api/v1/ai-agent/batch-ideas/${encodeURIComponent(batchId)}/ideas/${encodeURIComponent(ideaId)}/clarify`,
  batchIdeaPromote: (batchId, ideaId) => `${API_BASE}/api/v1/ai-agent/batch-ideas/${encodeURIComponent(batchId)}/ideas/${encodeURIComponent(ideaId)}/promote`,
  batchIdeasPromoteAll: (batchId) => `${API_BASE}/api/v1/ai-agent/batch-ideas/${encodeURIComponent(batchId)}/promote-all`,
  analyzeData:      `${API_BASE}/api/v1/ai-agent/analyze-data`,
  insightsUpload:   `${API_BASE}/api/v1/insights/upload`,
  insightsAnalyze:  `${API_BASE}/api/v1/insights/analyze`,
  insightsDatasets: `${API_BASE}/api/v1/insights/datasets`,
  insightsDeleteDataset: (datasetId) => `${API_BASE}/api/v1/insights/datasets/${encodeURIComponent(datasetId)}`,
  starters:         `${API_BASE}/api/v1/starters`,
  starterById:      (starterId) => `${API_BASE}/api/v1/starters/${encodeURIComponent(starterId)}`,
  deleteAnalysis:   (analysisId) => `${API_BASE}/api/v1/strategy/analyses/${encodeURIComponent(analysisId)}`,
  // Connector settings and PM sync profile
  connectorStatus: `${API_BASE}/api/v1/connectors/status`,
  connectorUpdate: (connectorId) => `${API_BASE}/api/v1/connectors/${encodeURIComponent(connectorId)}`,
  connectorCheck: (connectorId) => `${API_BASE}/api/v1/connectors/${encodeURIComponent(connectorId)}/check`,
  threadPmSync: (threadId) => `${API_BASE}/api/v1/connectors/threads/${encodeURIComponent(threadId)}/sync`,
  threadPreferredPmTool: (threadId) => `${API_BASE}/api/v1/connectors/threads/${encodeURIComponent(threadId)}/preferred-pm-tool`,
  threadJiraSync: (threadId) => `${API_BASE}/api/v1/connectors/threads/${encodeURIComponent(threadId)}/jira/sync`,
  threadSmartsheetSync: (threadId) => `${API_BASE}/api/v1/connectors/threads/${encodeURIComponent(threadId)}/smartsheet/sync`,
  threadJiraImport: (threadId) => `${API_BASE}/api/v1/connectors/threads/${encodeURIComponent(threadId)}/jira_sync/import`,
  threadSmartsheetImport: (threadId) => `${API_BASE}/api/v1/connectors/threads/${encodeURIComponent(threadId)}/smartsheet_sync/import`,
  pmSyncBindings: `${API_BASE}/api/v1/pm-sync/bindings`,
  pmSyncBinding: (bindingId) => `${API_BASE}/api/v1/pm-sync/bindings/${encodeURIComponent(bindingId)}`,
  pmSyncNow: (bindingId) => `${API_BASE}/api/v1/pm-sync/bindings/${encodeURIComponent(bindingId)}/sync`,
  pmSyncRecreateMissing: (bindingId) => `${API_BASE}/api/v1/pm-sync/bindings/${encodeURIComponent(bindingId)}/recreate-missing`,
  pmSyncUnlink: (bindingId) => `${API_BASE}/api/v1/pm-sync/bindings/${encodeURIComponent(bindingId)}/unlink`,
  pmSyncResume: (bindingId) => `${API_BASE}/api/v1/pm-sync/bindings/${encodeURIComponent(bindingId)}/resume`,
  pmSyncPreview: (threadId, planKey, groupUnderEpics = true) => `${API_BASE}/api/v1/pm-sync/preview?thread_id=${encodeURIComponent(threadId)}&plan_key=${encodeURIComponent(planKey || '')}&group_under_epics=${groupUnderEpics ? 'true' : 'false'}`,
  jiraProjects: `${API_BASE}/api/v1/pm-sync/jira/projects`,
  smartsheetSheets: `${API_BASE}/api/v1/pm-sync/smartsheet/sheets`,
  jiraTestConnection: `${API_BASE}/api/v1/pm-sync/jira/test-connection`,
  jiraConnect: `${API_BASE}/api/v1/pm-sync/jira/connect`,
  connectorHealth: (connectorId) => `${API_BASE}/api/v1/connectors/${encodeURIComponent(connectorId)}/health`,
  connectorAudit: (connectorId) => `${API_BASE}/api/v1/connectors/${encodeURIComponent(connectorId)}/audit`,
  salesforceOauthStart: `${API_BASE}/api/v1/connectors/salesforce/oauth/start`,
  salesforcePipelineSummary: `${API_BASE}/api/v1/connectors/salesforce/pipeline/summary`,
  snowflakeQuery: `${API_BASE}/api/v1/connectors/snowflake/query`,
  snowflakeKpis: `${API_BASE}/api/v1/connectors/snowflake/kpis`,
  generateIdeasFromConnector: `${API_BASE}/api/v1/connectors/generate-ideas`,
  connectorGenerateIdeas: `${API_BASE}/api/v1/connectors/generate-ideas`,
};
// ---- Session ID for memory that survives Safari ITP ----
const SID_KEY = 'jas_sid';
function getSid() {
  try {
    let sid = localStorage.getItem(SID_KEY);
    if (!sid) {
      sid = `web-${Math.random().toString(36).slice(2)}-${Date.now()}`;
      localStorage.setItem(SID_KEY, sid);
    }
    return sid;
  } catch {
    return `web-${Date.now()}`;
  }
}

async function _json(resp) {
  const text = await resp.text();
  try { return text ? JSON.parse(text) : {}; } catch { return { raw: text }; }
}

function sleep(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function formatRetryAfter(seconds) {
  const parsed = Number(seconds);
  if (!Number.isFinite(parsed) || parsed <= 0) return '';
  const rounded = Math.max(1, Math.ceil(parsed));
  if (rounded < 60) return `${rounded} second${rounded === 1 ? '' : 's'}`;
  const minutes = Math.floor(rounded / 60);
  const remainder = rounded % 60;
  if (!remainder) return `${minutes} minute${minutes === 1 ? '' : 's'}`;
  return `${minutes} minute${minutes === 1 ? '' : 's'} ${remainder} second${remainder === 1 ? '' : 's'}`;
}

const PLAN_JOB_POLL_MS = 2000;
// Longer than a background build can run, including one restart after an
// interruption (see _PLAN_JOB_STALE_SECONDS on the server).
const PLAN_JOB_MAX_WAIT_MS = 15 * 60 * 1000;

function buildHttpError(status, data) {
  let msg = data?.message || data?.error || data?.detail || `HTTP ${status}`;
  if (status === 429) {
    const retryHuman = data?.retry_after_human || formatRetryAfter(data?.retry_after_seconds);
    if (retryHuman && !String(msg).includes(retryHuman)) {
      msg = `${msg} Try again in about ${retryHuman}.`;
    }
  }
  const err = new Error(msg);
  err.status = status;
  err.data = data;
  if (status === 402) {
    const code = String(data?.code || '').trim().toLowerCase();
    if (
      (code === 'credits_exhausted' || code === 'insufficient_credits' || code === 'thinking_power_exhausted')
      && Date.now() - lastCreditsExhaustedNoticeAt > 1500
    ) {
      lastCreditsExhaustedNoticeAt = Date.now();
      window.dispatchEvent(new CustomEvent(AUTH_EVENTS.CREDITS_EXHAUSTED_EVENT, {
        detail: {
          status: 402,
          code,
          message: data?.error || "You've reached your monthly thinking power.",
          upgradeUrl: data?.upgrade_url || '/account?tab=packs',
        },
      }));
    }
  }
  if (status === 429) {
    err.retryAfterSeconds = Number(data?.retry_after_seconds || 0) || null;
    err.retryAfterHuman = data?.retry_after_human || formatRetryAfter(err.retryAfterSeconds);
  }
  return err;
}

function shouldRetryRequest(method, opts = {}, error) {
  const normalized = String(method || 'GET').toUpperCase();
  const retryableRequest = normalized === 'GET' || Boolean(opts.retryable);
  if (!retryableRequest) return false;
  if (!error) return false;
  if (error.name === 'AbortError') return false;
  if (typeof error.status === 'number') {
    return RETRYABLE_STATUS_CODES.has(error.status);
  }
  return true;
}

function makeAIRequestIdempotencyKey() {
  if (window.crypto?.randomUUID) return window.crypto.randomUUID();
  return `jaspen-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function fetchWithRetry(url, fetchOptions, { method = 'GET', retryable = false } = {}) {
  let lastError = null;
  for (let attempt = 0; attempt <= RETRY_BACKOFF_MS.length; attempt += 1) {
    try {
      const resp = await fetch(url, fetchOptions);
      if (!resp.ok) {
        let parsedError = null;
        try {
          await parseErrorResponse(resp);
        } catch (error) {
          parsedError = error;
        }
        if (!shouldRetryRequest(method, { retryable }, parsedError) || attempt >= RETRY_BACKOFF_MS.length) {
          throw parsedError;
        }
        lastError = parsedError;
      } else {
        return resp;
      }
    } catch (error) {
      lastError = error;
      if (!shouldRetryRequest(method, { retryable }, error) || attempt >= RETRY_BACKOFF_MS.length) {
        throw error;
      }
    }
    await sleep(RETRY_BACKOFF_MS[attempt]);
  }
  throw lastError || new Error('Request failed');
}

async function _fetch(url, opts = {}) {
  const method = String(opts.method || 'GET').toUpperCase();
  const mutationKey = !['GET', 'HEAD', 'OPTIONS'].includes(method)
    ? makeAIRequestIdempotencyKey()
    : null;
  const headers = {
    ...buildAuthHeaders({ 'Content-Type': 'application/json' }, method),
    ...(opts.sidOverride ? { 'X-Session-ID': opts.sidOverride } : opts.withSid ? { 'X-Session-ID': getSid() } : {}),
    ...(opts.headers || {}),
    ...(mutationKey && !(opts.headers || {})['X-Jaspen-Idempotency-Key']
      ? { 'X-Jaspen-Idempotency-Key': mutationKey }
      : {}),
  };
  let lastError = null;
  for (let attempt = 0; attempt <= RETRY_BACKOFF_MS.length; attempt += 1) {
    try {
      const resp = await fetch(url, { credentials: 'include', cache: 'no-store', ...opts, headers });
      const data = await _json(resp);
      if (!resp.ok) {
        throw buildHttpError(resp.status, data);
      }
      return data;
    } catch (error) {
      lastError = error;
      if (!shouldRetryRequest(method, opts, error) || attempt >= RETRY_BACKOFF_MS.length) {
        throw error;
      }
      await sleep(RETRY_BACKOFF_MS[attempt]);
    }
  }
  throw lastError || new Error('Request failed');
}

async function postJSON(url, body, { withSid = false, sidOverride, ...options } = {}) {
  return _fetch(url, { method: 'POST', body: JSON.stringify(body ?? {}), withSid, sidOverride, ...options });
}
async function getJSON(url, { withSid = false, sidOverride } = {}) {
  return _fetch(url, { method: 'GET', withSid, sidOverride });
}
async function putJSON(url, body, { withSid = false, sidOverride } = {}) {
  return _fetch(url, { method: 'PATCH', body: JSON.stringify(body ?? {}), withSid, sidOverride });
}
async function patchJSON(url, body, { withSid = false, sidOverride } = {}) {
  return _fetch(url, { method: 'PATCH', body: JSON.stringify(body ?? {}), withSid, sidOverride });
}

/**
 * PATCH /threads/<id> with the revision this client last observed.
 *
 * The server REQUIRES `base_revision` for a shared project in a multi-member
 * organization and refuses the write with 409 when it is missing or stale, so
 * every mutation of a thread goes through here rather than calling patchJSON
 * on updateThread directly.
 *
 * The error is re-thrown untouched. Nothing here retries, and nothing re-sends
 * the body against the newer revision -- resolving a conflict is the user's
 * call, made against content they can actually see.
 */
async function patchThread(threadId, body = {}, { withSid = true } = {}) {
  const known = getThreadRevision(threadId);
  const payload = { ...(body || {}) };
  if (payload.base_revision == null && known != null) {
    payload.base_revision = known;
  }
  const data = await patchJSON(endpoints.updateThread(threadId), payload, { withSid });
  return captureRevision(threadId, data);
}

async function upsertJSON(url, body, { withSid = false, sidOverride } = {}) {
  return _fetch(url, { method: 'PUT', body: JSON.stringify(body ?? {}), withSid, sidOverride });
}
async function del(url, { withSid = false, sidOverride } = {}) {
  return _fetch(url, { method: 'DELETE', withSid, sidOverride });
}

async function parseErrorResponse(resp) {
  const text = await resp.text().catch(() => '');
  try {
    const data = text ? JSON.parse(text) : {};
    if (resp.status === 429) {
      const retryAfterHeader = resp.headers.get('Retry-After');
      const retryAfterSeconds = Number(data?.retry_after_seconds || retryAfterHeader || 0) || null;
      if (retryAfterSeconds && !data?.retry_after_seconds) data.retry_after_seconds = retryAfterSeconds;
      if (!data?.retry_after_human && retryAfterSeconds) data.retry_after_human = formatRetryAfter(retryAfterSeconds);
    }
    throw buildHttpError(resp.status, data);
  } catch (parseError) {
    if (parseError?.status) throw parseError;
    const err = new Error(text || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.data = { raw: text };
    if (resp.status === 429) {
      const retryAfterHeader = resp.headers.get('Retry-After');
      const retryAfterSeconds = Number(retryAfterHeader || 0) || null;
      err.retryAfterSeconds = retryAfterSeconds;
      err.retryAfterHuman = formatRetryAfter(retryAfterSeconds);
      if (err.retryAfterHuman) {
        err.message = `You've hit a temporary request limit. Please try again in about ${err.retryAfterHuman}. If you need higher throughput, you can upgrade your plan or add credits from Account.`;
      }
    }
    throw err;
  }
}

async function downloadBinary(url) {
  const resp = await fetchWithRetry(url, {
    method: 'GET',
    credentials: 'include',
    cache: 'no-store',
    headers: buildAuthHeaders({}, 'GET'),
  }, { method: 'GET' });

  const blob = await resp.blob();
  const disposition = resp.headers.get('content-disposition') || '';
  const match =
    disposition.match(/filename\*=UTF-8''([^;]+)/i) ||
    disposition.match(/filename="?([^"]+)"?/i);
  const filename = match?.[1] ? decodeURIComponent(match[1]) : null;
  return { blob, filename, contentType: resp.headers.get('content-type') || '' };
}

async function postForm(url, form, { withSid = false, sidOverride, retryable = false } = {}) {
  const headers = {
    ...buildAuthHeaders({}, 'POST'),
    ...(sidOverride ? { 'X-Session-ID': sidOverride } : withSid ? { 'X-Session-ID': getSid() } : {}),
    'X-Jaspen-Idempotency-Key': makeAIRequestIdempotencyKey(),
  };
  const resp = await fetchWithRetry(url, {
    method: 'POST',
    credentials: 'include',
    cache: 'no-store',
    headers,
    body: form,
  }, { method: 'POST', retryable });
  return _json(resp);
}

function buildConversationForm(fields = {}, files = []) {
  const form = new FormData();
  Object.entries(fields || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    if (typeof value === 'object') {
      form.append(key, JSON.stringify(value));
      return;
    }
    form.append(key, String(value));
  });
  (Array.isArray(files) ? files : []).forEach((file) => {
    if (file instanceof File) form.append('files', file);
  });
  return form;
}

async function openRetriedStream(url, { body, sid, isForm = false, signal = null } = {}) {
  const baseHeaders = isForm
    ? buildAuthHeaders({ Accept: 'text/event-stream' }, 'POST')
    : buildAuthHeaders({
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    }, 'POST');
  return fetchWithRetry(url, {
    method: 'POST',
    credentials: 'include',
    cache: 'no-store',
    headers: {
      ...baseHeaders,
      'X-Session-ID': sid || getSid(),
      'X-Jaspen-Idempotency-Key': makeAIRequestIdempotencyKey(),
    },
    body,
    signal,
  }, { method: 'POST', retryable: true });
}

function parseSseChunk(chunk) {
  const lines = String(chunk || '').split('\n');
  const dataLines = [];
  for (const line of lines) {
    if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trimStart());
    }
  }
  if (!dataLines.length) return null;
  try {
    return JSON.parse(dataLines.join('\n'));
  } catch {
    return null;
  }
}

function normalizeStart(data) {
  return {
    session_id: data.session_id || data.analysis_id,
    message:    data.reply      || data.message || data.question,
    readiness_score: data.readiness_score ?? 0,
    status: data.status || 'gathering_info',
  };
}

// Shared intake system prompt
const INTAKE_SYSTEM_PROMPT = `
You conduct a natural business discovery chat.
- One concise question at a time.
- Reference what the user already said; no rigid questionnaire.
- Never repeat the same question verbatim; adapt wording if needed.
- Keep it friendly, crisp, and progress toward building a Jaspen scorecard.
`.trim();

export const Jaspen = {

  // PROMPT ALIGNMENT: `adoptScenario` is handled by this existing `scenario` function.
  // It now correctly returns the result of the `applyScenario` call, which is the adopted snapshot.
  async scenario(payload) {
    const threadId =
      payload?.thread_id ||
      payload?.session_id ||
      payload?.analysis_id;

    if (!threadId) {
      throw new Error('Jaspen.scenario: thread_id/session_id is required');
    }

    if (payload?.scenario_id) {
      return await postJSON(
        endpoints.applyScenario(payload.scenario_id, threadId),
        {},
        { withSid: true }
      );
    }

    const deltas =
      (payload?.deltas && typeof payload.deltas === 'object')
        ? payload.deltas
        : (payload?.changes && typeof payload.changes === 'object')
          ? payload.changes
          : {};

    const label =
      payload?.label ||
      (typeof payload?.scenario_description === 'string' && payload.scenario_description) ||
      'Custom Scenario';

    const created = await postJSON(
      endpoints.createScenario(threadId),
      {
        deltas,
        label,
        session_id: threadId,
        baseline: payload?.baseline || null,
      },
      { withSid: true }
    );

    const scenarioId =
      created?.scenario_id ||
      created?.scenario?.scenario_id;

    if (!scenarioId) {
      throw new Error('Jaspen.scenario: failed to create scenario (no scenario_id)');
    }

    // Apply the scenario and return the resulting analysis snapshot
    return await postJSON(
      endpoints.applyScenario(scenarioId, threadId),
      {},
      { withSid: true }
    );
  },

  // ---------- Unified Chat ----------
  async chat({ message, conversation_history, analysis_context, view_context, analysis_id, abortSignal = null }) {
    const data = await postJSON(
      endpoints.chat,
      {
        message,
        conversation_history,
        analysis_context,
        // view_context is what the backend actually grounds the prompt on
        // (current view/tab, the on-screen ideas, WBS summary). analysis_context
        // is kept for backward-compat but is NOT used for prompt grounding.
        view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
        analysis_id,
        // Explicitly include thread_id so the backend session lookup succeeds
        thread_id: analysis_id,
      },
      // Use the thread's own ID as the session identifier so the backend finds
      // the right session rather than falling back to the localStorage SID.
      analysis_id ? { sidOverride: analysis_id, signal: abortSignal } : { withSid: true, signal: abortSignal }
    );
    return {
      text: data.response || data.reply || String(data),
      // Tool side-effects the agent ran this turn. The workspace uses these to
      // decide whether to re-fetch the open artifact (e.g. an in-place
      // scorecard edit/re-score) so the canvas reflects the change live.
      mutations: Array.isArray(data.mutations) ? data.mutations : [],
      actions: Array.isArray(data.actions) ? data.actions : [],
    };
  },

  // ---------- Conversational intake (via /api/v1/ai-agent) ----------
async convoStart({ description, project_id, model_type, strategy_objective, decision_kit, intake_context, view_context, lever_defaults, starter_id, data_context_connector_ids, attachments }) {
    // Default project_id for testing - replace with real project selection later
    const pid = project_id || 'default-jas-project';

    const hasAttachments = Array.isArray(attachments) && attachments.length > 0;
    const data = hasAttachments
      ? await postForm(
        endpoints.convoStart,
        buildConversationForm({
          message: description,
          project_id: pid,
          name: description.substring(0, 60) || 'New Idea',
          model_type: model_type || undefined,
          strategy_objective: strategy_objective || undefined,
          decision_kit: decision_kit || undefined,
          intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
          view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
          lever_defaults: lever_defaults && typeof lever_defaults === 'object' ? lever_defaults : undefined,
          starter_id: starter_id || undefined,
          data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
        }, attachments),
        { withSid: true, retryable: true }
      )
      : await postJSON(
        endpoints.convoStart,
        {
          message: description,
          project_id: pid,
          name: description.substring(0, 60) || 'New Idea',
          model_type: model_type || undefined,
          strategy_objective: strategy_objective || undefined,
          decision_kit: decision_kit || undefined,
          intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
          view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
          lever_defaults: lever_defaults && typeof lever_defaults === 'object' ? lever_defaults : undefined,
          starter_id: starter_id || undefined,
          data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
        },
        { withSid: true }
      );

    return {
      session_id: data.thread_id || data.session_id,
      thread_id: data.thread_id || null,
      message: data.message || data.reply,
      assistant_message_index: data.assistant_message_index,
      readiness: data.readiness || { percent: 0, categories: [] },
      model_type: data.model_type || null,
      strategy_objective: data.strategy_objective || null,
      decision_kit: data.decision_kit || null,
      decision_kit_family: data.decision_kit_family || null,
      decision_kit_suggestion: data.decision_kit_suggestion || null,
      intake_context: data.intake_context || null,
      status: data.status || 'gathering_info',
    };
  },
async convoContinue({ session_id, user_message, conversation_history, model_type, strategy_objective, intake_context, view_context, data_context_connector_ids, attachments }) {
    const hasAttachments = Array.isArray(attachments) && attachments.length > 0;
    const data = hasAttachments
      ? await postForm(
        endpoints.convoNext,
        buildConversationForm({
          thread_id: session_id,
          message: user_message,
          model_type: model_type || undefined,
          strategy_objective: strategy_objective || undefined,
          intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
          view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
          data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
        }, attachments),
        { withSid: true, retryable: true }
      )
      : await postJSON(
        endpoints.convoNext,
        {
          thread_id: session_id,
          message: user_message,
          model_type: model_type || undefined,
          strategy_objective: strategy_objective || undefined,
          intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
          view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
          data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
        },
        { withSid: true }
      );

    return {
      ...data,
      message: data.message || data.reply,
      assistant_message_index: data.assistant_message_index,
      readiness: data.readiness || { percent: 0, categories: [] },
      model_type: data.model_type || null,
      strategy_objective: data.strategy_objective || null,
    };
  },
  async streamConversationStart({
    description,
    project_id,
    model_type,
    strategy_objective,
    decision_kit,
    intake_context,
    view_context,
    lever_defaults,
    starter_id,
    data_context_connector_ids,
    attachments,
    onDelta,
    onToolUse,
    onToolResult,
    onToolStatus,
    onDone,
    abortSignal = null,
  }) {
    const url = `${endpoints.convoStart}?stream=true`;
    const pid = project_id || 'default-jas-project';
    const hasAttachments = Array.isArray(attachments) && attachments.length > 0;
    const body = hasAttachments
      ? buildConversationForm({
        message: description,
        project_id: pid,
        name: description.substring(0, 60) || 'New Idea',
        model_type: model_type || undefined,
        strategy_objective: strategy_objective || undefined,
        decision_kit: decision_kit || undefined,
        intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
        view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
        lever_defaults: lever_defaults && typeof lever_defaults === 'object' ? lever_defaults : undefined,
        starter_id: starter_id || undefined,
        data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
      }, attachments)
      : JSON.stringify({
        message: description,
        project_id: pid,
        name: description.substring(0, 60) || 'New Idea',
        model_type: model_type || undefined,
        strategy_objective: strategy_objective || undefined,
        decision_kit: decision_kit || undefined,
        intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
        view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
        lever_defaults: lever_defaults && typeof lever_defaults === 'object' ? lever_defaults : undefined,
        starter_id: starter_id || undefined,
        data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
      });
    const resp = await openRetriedStream(url, {
      sid: getSid(),
      body,
      isForm: hasAttachments,
      signal: abortSignal,
    });

    // A non-OK response here (e.g. 402 out of thinking power) is NOT an SSE stream —
    // parse it so the user gets a clear message (and the credits-exhausted event
    // fires) instead of a generic "hit an error" bubble.
    if (!resp.ok) {
      await parseErrorResponse(resp);
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      throw new Error('Streaming not supported by this browser.');
    }

    const decoder = new TextDecoder();
    let buffer = '';
    let donePayload = null;

    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });

      let boundary = buffer.indexOf('\n\n');
      while (boundary >= 0) {
        const rawChunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const payload = parseSseChunk(rawChunk);
        if (payload) {
          if (payload.type === 'delta' && payload.text) onDelta?.(payload.text);
          else if (payload.type === 'tool_use') onToolUse?.(payload);
          else if (payload.type === 'tool_result') onToolResult?.(payload);
          else if (payload.type === 'tool_status') onToolStatus?.(payload);
          else if (payload.type === 'done') {
            donePayload = payload;
            onDone?.(payload);
          } else if (payload.type === 'error') {
            const err = new Error(payload.error || 'Streaming request failed');
            err.data = payload;
            throw err;
          }
        }
        boundary = buffer.indexOf('\n\n');
      }

      if (done) break;
    }

    if (!donePayload) {
      throw new Error('Streaming response ended without a done event.');
    }
    return donePayload;
  },
  async streamConversation({
    session_id,
    user_message,
    model_type,
    strategy_objective,
    intake_context,
    view_context,
    data_context_connector_ids,
    attachments,
    onDelta,
    onToolUse,
    onToolResult,
    onToolStatus,
    onDone,
    abortSignal = null,
  }) {
    const url = `${endpoints.convoNext}?stream=true`;
    const hasAttachments = Array.isArray(attachments) && attachments.length > 0;
    const body = hasAttachments
      ? buildConversationForm({
        thread_id: session_id,
        message: user_message,
        model_type: model_type || undefined,
        strategy_objective: strategy_objective || undefined,
        intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
        view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
        data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
      }, attachments)
      : JSON.stringify({
        thread_id: session_id,
        message: user_message,
        model_type: model_type || undefined,
        strategy_objective: strategy_objective || undefined,
        intake_context: intake_context && typeof intake_context === 'object' ? intake_context : undefined,
        view_context: view_context && typeof view_context === 'object' ? view_context : undefined,
        data_context_connector_ids: Array.isArray(data_context_connector_ids) ? data_context_connector_ids : undefined,
      });
    const resp = await openRetriedStream(url, {
      sid: getSid(),
      body,
      isForm: hasAttachments,
      signal: abortSignal,
    });

    // A non-OK response here (e.g. 402 out of thinking power) is NOT an SSE stream —
    // parse it so the user gets a clear message (and the credits-exhausted event
    // fires) instead of a generic "hit an error" bubble.
    if (!resp.ok) {
      await parseErrorResponse(resp);
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      throw new Error('Streaming not supported by this browser.');
    }

    const decoder = new TextDecoder();
    let buffer = '';
    let donePayload = null;

    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });

      let boundary = buffer.indexOf('\n\n');
      while (boundary >= 0) {
        const rawChunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const payload = parseSseChunk(rawChunk);
        if (payload) {
          if (payload.type === 'delta' && payload.text) onDelta?.(payload.text);
          else if (payload.type === 'tool_use') onToolUse?.(payload);
          else if (payload.type === 'tool_result') onToolResult?.(payload);
          else if (payload.type === 'tool_status') onToolStatus?.(payload);
          else if (payload.type === 'done') {
            donePayload = payload;
            onDone?.(payload);
          } else if (payload.type === 'error') {
            const err = new Error(payload.error || 'Streaming request failed');
            err.data = payload;
            throw err;
          }
        }
        boundary = buffer.indexOf('\n\n');
      }

      if (done) break;
    }

    if (!donePayload) {
      throw new Error('Streaming response ended without a done event.');
    }
    return donePayload;
  },
  async streamRegenerate({
    session_id,
    model_type,
    onDelta,
    onToolUse,
    onToolResult,
    onToolStatus,
    onDone,
  }) {
    const url = `${endpoints.regenerate}?stream=true`;
    const resp = await openRetriedStream(url, {
      sid: getSid(),
      body: JSON.stringify({
        thread_id: session_id,
        model_type: model_type || undefined,
      }),
    });

    // A non-OK response here (e.g. 402 out of thinking power) is NOT an SSE stream —
    // parse it so the user gets a clear message (and the credits-exhausted event
    // fires) instead of a generic "hit an error" bubble.
    if (!resp.ok) {
      await parseErrorResponse(resp);
    }

    const reader = resp.body?.getReader();
    if (!reader) {
      throw new Error('Streaming not supported by this browser.');
    }

    const decoder = new TextDecoder();
    let buffer = '';
    let donePayload = null;

    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done });

      let boundary = buffer.indexOf('\n\n');
      while (boundary >= 0) {
        const rawChunk = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const payload = parseSseChunk(rawChunk);
        if (payload) {
          if (payload.type === 'delta' && payload.text) onDelta?.(payload.text);
          else if (payload.type === 'tool_use') onToolUse?.(payload);
          else if (payload.type === 'tool_result') onToolResult?.(payload);
          else if (payload.type === 'tool_status') onToolStatus?.(payload);
          else if (payload.type === 'done') {
            donePayload = payload;
            onDone?.(payload);
          } else if (payload.type === 'error') {
            const err = new Error(payload.error || 'Regenerate stream error');
            err.data = payload;
            throw err;
          }
        }
        boundary = buffer.indexOf('\n\n');
      }

      if (done) break;
    }

    if (!donePayload) {
      throw new Error('Regenerate stream ended without a done event.');
    }
    return donePayload;
  },
  async messageFeedback(threadId, messageIndex, value, note) {
    const payload = { value };
    if (typeof note === 'string') payload.note = note;
    return postJSON(
      endpoints.messageFeedback(threadId, messageIndex),
      payload,
      { withSid: true }
    );
  },
  // Approves the exact rubric version shown, directly: no AI turn, no thinking power.
  async approveRubric(threadId, version) {
    return postJSON(endpoints.approveRubric(threadId), { version }, { withSid: true });
  },
  async undoMutations(threadId) {
    return postJSON(
      endpoints.undoMutations,
      { thread_id: threadId },
      { withSid: true }
    );
  },
  // ---------- Thread bundle (messages + latest analysis + scenarios) ----------
  async fetchBundle(threadId, { msgLimit = 50, scnLimit = 50 } = {}) {
    if (!threadId) throw new Error('Jaspen.fetchBundle: threadId required');

    const url = endpoints.threadBundle(threadId, msgLimit, scnLimit);

    const res = await fetch(url, {
      method: 'GET',
      credentials: 'include',
      headers: {
        ...buildAuthHeaders({}, 'GET'),
        'Content-Type': 'application/json',
        'X-Session-ID': getSid(),
      },
    });

    if (!res.ok) {
      const txt = await res.text().catch(() => '');
      throw new Error(`${url} -> ${res.status} ${txt}`);
    }
    return res.json();
  },

  // ---------- Workspace (Beta) cosmetic overrides ----------
  async getScorecardForWorkspace(threadId, scorecardId) {
    if (!threadId || !scorecardId) throw new Error('threadId and scorecardId required');
    const url = endpoints.scorecardForWorkspace(threadId, scorecardId);
    const res = await fetch(url, {
      method: 'GET',
      credentials: 'include',
      headers: {
        ...buildAuthHeaders({}, 'GET'),
        'Content-Type': 'application/json',
        'X-Session-ID': getSid(),
      },
    });
    if (!res.ok) {
      const txt = await res.text().catch(() => '');
      throw new Error(`${url} -> ${res.status} ${txt}`);
    }
    return res.json();
  },

  async getScorecardOverrides(threadId, scorecardId) {
    if (!threadId || !scorecardId) throw new Error('threadId and scorecardId required');
    const url = endpoints.scorecardOverrides(threadId, scorecardId);
    const res = await fetch(url, {
      method: 'GET',
      credentials: 'include',
      headers: {
        ...buildAuthHeaders({}, 'GET'),
        'Content-Type': 'application/json',
        'X-Session-ID': getSid(),
      },
    });
    if (!res.ok) {
      const txt = await res.text().catch(() => '');
      throw new Error(`${url} -> ${res.status} ${txt}`);
    }
    const data = await res.json();
    return (data && typeof data.display_overrides === 'object') ? data.display_overrides : {};
  },

  async patchScorecardOverrides(threadId, scorecardId, overrides) {
    if (!threadId || !scorecardId) throw new Error('threadId and scorecardId required');
    const url = endpoints.scorecardOverrides(threadId, scorecardId);
    const body = JSON.stringify({ display_overrides: overrides || {} });
    const res = await fetch(url, {
      method: 'PATCH',
      credentials: 'include',
      headers: {
        ...buildAuthHeaders({}, 'PATCH'),
        'Content-Type': 'application/json',
        'X-Session-ID': getSid(),
      },
      body,
    });
    if (!res.ok) {
      // The server explains a refused edit in plain words; show that, not the
      // request URL and raw body.
      const body = await res.json().catch(() => ({}));
      const error = new Error(
        (body && typeof body.error === 'string' && body.error) || 'Could not save these edits.',
      );
      error.status = res.status;
      error.code = body?.code || null;
      throw error;
    }
    const data = await res.json();
    return (data && typeof data.display_overrides === 'object') ? data.display_overrides : {};
  },

  async getAcceptedExposures(threadId) {
    if (!threadId) throw new Error('threadId is required');
    return getJSON(endpoints.acceptedExposures(threadId), { withSid: true });
  },

  async acceptExposure(threadId, exposure) {
    if (!threadId) throw new Error('threadId is required');
    return postJSON(endpoints.acceptedExposures(threadId), exposure, { withSid: true });
  },

  // ===========================
  // ===== NEW helper APIs =====
  // ===========================

  // PROMPT ALIGNMENT: Add beginProject method that sends threadBundleId (sid) and scorecardId
  async beginProject({ threadBundleId, scorecardId, projectName }) {
    return await postJSON(
      endpoints.beginProject,
      {
        sid: threadBundleId,
        scorecard_id: scorecardId,
        project_name: projectName,
        dry_run: false,
        persist: true,
        mode: 'replace',
        commit_message: `begin-project from Jaspen (scorecard: ${scorecardId})`
      },
      { withSid: true }
    );
  },

  /**
   * Adopt a scenario scorecard as the current scorecard
   */
  async adoptScorecard(threadId, scorecardId) {
    return _fetch(
      `${API_BASE}/api/v1/strategy/threads/${encodeURIComponent(threadId)}/adopt`,
      {
        method: 'POST',
        retryable: true,
        body: JSON.stringify({ analysis_id: scorecardId }),
      }
    );
  },

  // Analyses / Scorecards
  listScorecards: async (threadId, { limit = 20, offset = 0 } = {}) =>
    getJSON(`${endpoints.listAnalyses(threadId)}?limit=${limit}&offset=${offset}`, { withSid: true }),

  getScorecard: async (analysis_id) =>
    getJSON(endpoints.deleteAnalysis(analysis_id), { withSid: true }), // Note: deleteAnalysis endpoint seems misnamed if it's for GET

  deleteAnalysis: async (analysis_id) =>
    del(endpoints.deleteAnalysis(analysis_id), { withSid: true }),

  // ---------- Sessions / threads lifecycle ----------
  // Soft-delete (default) or hard-purge (`hard: true`). Soft-delete sets
  // archived_at + a 30-day purge_after window, and writes a de-identified
  // ledger row that survives the eventual hard purge.
  deleteThread: async (threadId, { hard = false } = {}) =>
    del(endpoints.deleteThread(threadId, { hard }), { withSid: true }),

  // Convenience POST that always hard-purges (no query string juggling).
  purgeThread: async (threadId) =>
    postJSON(endpoints.purgeThread(threadId), {}, { withSid: true }),

  // Undo a soft-delete within the grace window.
  restoreThread: async (threadId) =>
    postJSON(endpoints.restoreThread(threadId), {}, { withSid: true }),

  // Scenarios
  createScenario: async (threadId, { deltas = {}, label, session_id, baseline } = {}) => {
    const result = captureRevision(threadId, await postJSON(
      endpoints.createScenario(threadId),
      { deltas, label, session_id: session_id || threadId, baseline: baseline || null },
      { withSid: true },
    ));
    return captureScenarioBasis(result?.scenario_id, result);
  },

  listScenarios: async (threadId, { limit = 50, offset = 0 } = {}) => {
    const result = captureRevision(threadId, await getJSON(
      `${endpoints.listScenarios(threadId)}?limit=${limit}&offset=${offset}`,
      { withSid: true },
    ));
    (result?.scenarios || []).forEach((scenario) => captureScenarioBasis(null, scenario));
    return result;
  },

  updateScenario: async (scenario_id, { thread_id, deltas = {}, label, expected_updated_at } = {}) => {
    const body = { deltas, label, ...(expected_updated_at ? { expected_updated_at } : {}) };
    const result = captureRevision(thread_id, await enqueueScenarioWrite(
      scenario_id,
      body,
      (queuedBody) => putJSON(
        endpoints.updateScenario(scenario_id, thread_id),
        queuedBody,
        { withSid: true },
      ),
    ));
    return captureScenarioBasis(scenario_id, result);
  },

  applyScenario: async (scenario_id, thread_id) => {
    const result = captureRevision(thread_id, await enqueueScenarioWrite(
      scenario_id,
      {},
      (queuedBody) => _fetch(endpoints.applyScenario(scenario_id, thread_id), {
        method: 'POST',
        body: JSON.stringify(queuedBody),
        withSid: true,
      }),
    ));
    return captureScenarioBasis(scenario_id, result);
  },

  adoptScenario: async (scenario_id, thread_id) => {
    const result = captureRevision(thread_id, await enqueueScenarioWrite(
      scenario_id,
      thread_id ? { thread_id } : {},
      (queuedBody) => _fetch(endpoints.adoptScenario(scenario_id, thread_id), {
        method: 'POST',
        body: JSON.stringify(queuedBody),
        withSid: true,
      }),
    ));
    return captureScenarioBasis(scenario_id, result);
  },

  deleteScenario: async (scenario_id, thread_id) => captureRevision(
    thread_id,
    await enqueueScenarioWrite(
      scenario_id,
      {},
      (queuedBody) => _fetch(endpoints.updateScenario(scenario_id, thread_id), {
        method: 'DELETE',
        body: JSON.stringify(queuedBody),
        withSid: true,
      }),
    ),
  ),

  renameSnapshot: async (threadId, snapshotId, label, options = {}) =>
    patchJSON(
      endpoints.scorecardSnapshot(threadId, snapshotId),
      {
        label,
        ...(options?.expected_selected_scorecard_id ? { expected_selected_scorecard_id: options.expected_selected_scorecard_id } : {}),
        ...(options?.expected_snapshot_id ? { expected_snapshot_id: options.expected_snapshot_id } : {}),
        ...(options?.expected_snapshot_revision ? { expected_snapshot_revision: options.expected_snapshot_revision } : {}),
      },
      { withSid: true }
    ),

  deleteSnapshot: async (threadId, snapshotId, options = {}) => {
    const params = new URLSearchParams();
    if (options?.expected_selected_scorecard_id) params.set('expected_selected_scorecard_id', String(options.expected_selected_scorecard_id));
    if (options?.expected_snapshot_id) params.set('expected_snapshot_id', String(options.expected_snapshot_id));
    if (options?.expected_snapshot_revision) params.set('expected_snapshot_revision', String(options.expected_snapshot_revision));
    const query = params.toString();
    const url = `${endpoints.scorecardSnapshot(threadId, snapshotId)}${query ? `?${query}` : ''}`;
    return del(url, { withSid: true });
  },

  setActiveSnapshot: async (threadId, snapshotId, options = {}) =>
    patchJSON(
      endpoints.scorecardSnapshot(threadId, snapshotId),
      {
        active: true,
        ...(options?.expected_selected_scorecard_id ? { expected_selected_scorecard_id: options.expected_selected_scorecard_id } : {}),
        ...(options?.expected_snapshot_id ? { expected_snapshot_id: options.expected_snapshot_id } : {}),
        ...(options?.expected_snapshot_revision ? { expected_snapshot_revision: options.expected_snapshot_revision } : {}),
      },
      { withSid: true }
    ),

  generateAiScenario: async (threadId, promptOrPayload = '') => {
    const payload = (promptOrPayload && typeof promptOrPayload === 'object')
      ? promptOrPayload
      : { prompt: String(promptOrPayload || '').trim() };
    const result = captureRevision(threadId, await postJSON(
      endpoints.aiScenario(threadId),
      payload,
      { withSid: true },
    ));
    return captureScenarioBasis(result?.scenario_id, result);
  },

  setThreadObjective: async (threadId, strategy_objective, objective_explicitly_set = true) =>
    patchThread(threadId, { strategy_objective, objective_explicitly_set }),
  setThreadDecisionKit: async (threadId, decision_kit, decision_kit_source = 'user', { confirm = false } = {}) =>
    patchThread(threadId, {
      decision_kit,
      decision_kit_source,
      ...(confirm ? { confirm_decision_kit_change: true } : {}),
    }),
  setThreadIntakeContext: async (threadId, intake_context = {}, strategy_objective = null, objective_explicitly_set = true) =>
    patchThread(threadId, {
      intake_context: intake_context && typeof intake_context === 'object' ? intake_context : {},
      ...(strategy_objective ? { strategy_objective } : {}),
      objective_explicitly_set,
    }),

  // A committed build runs as a background job on the server: the POST
  // returns a job id at once, and this waits on the job so callers still get
  // the finished plan (or the error) exactly as before.
  generateAiWbs: async (threadId, scenarioIdOrPayload = null, { abortSignal = null } = {}) => {
    const payload = (scenarioIdOrPayload && typeof scenarioIdOrPayload === 'object')
      ? scenarioIdOrPayload
      : { scenario_id: scenarioIdOrPayload || null };
    const background = payload.commit !== false;
    const started = await postJSON(
      endpoints.aiWbs(threadId),
      background ? { ...payload, background: true } : payload,
      { withSid: true, signal: abortSignal },
    );
    if (!started?.job_id) return capturePlanBasis(threadId, started, payload?.scorecard_id);
    const deadline = Date.now() + PLAN_JOB_MAX_WAIT_MS;
    while (Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, PLAN_JOB_POLL_MS));
      if (abortSignal?.aborted) {
        const aborted = new Error('Plan build cancelled.');
        aborted.name = 'AbortError';
        throw aborted;
      }
      const job = await getJSON(endpoints.aiWbsJob(threadId, started.job_id), { withSid: true });
      if (job?.status === 'done') {
        return capturePlanBasis(
          threadId,
          captureRevision(threadId, job.result),
          payload?.scorecard_id,
        );
      }
      if (job?.status === 'failed') throw buildHttpError(job.result_status || 500, job.result || {});
    }
    throw buildHttpError(504, { error: "Jaspen couldn't finish building this plan — try again. Your existing plan was not changed." });
  },

  getThreadWbs: async (threadId, scorecardId = null) => {
    const base = endpoints.threadWbs(threadId);
    const url = scorecardId
      ? `${base}?scorecard_id=${encodeURIComponent(scorecardId)}`
      : base;
    return capturePlanBasis(
      threadId,
      captureRevision(threadId, await getJSON(url, { withSid: true })),
      scorecardId,
    );
  },

  upsertThreadWbs: async (threadId, project_wbs, scorecardId = null) => {
    const body = scorecardId ? { project_wbs, scorecard_id: scorecardId } : { project_wbs };
    return capturePlanBasis(
      threadId,
      captureRevision(threadId, await enqueuePlanWrite(
        threadId,
        scorecardId,
        body,
        (queuedBody) => putJSON(
          endpoints.threadWbs(threadId),
          queuedBody,
          { withSid: true },
        ),
      )),
      scorecardId,
    );
  },

  // Re-anchor an existing execution plan to a new project start date. The
  // backend shifts every task's start/due by the same delta so manual per-task
  // adjustments are preserved (the whole schedule slides). startDate is a
  // YYYY-MM-DD string. Returns { project_wbs, start_date, shifted_days }.
  setThreadWbsStartDate: async (threadId, startDate, scorecardId = null) => {
    const body = {
      start_date: startDate,
      ...(scorecardId ? { scorecard_id: scorecardId } : {}),
    };
    return capturePlanBasis(threadId, captureRevision(threadId, await enqueuePlanWrite(
      threadId,
      scorecardId,
      body,
      (queuedBody) => postJSON(
        endpoints.threadWbsStartDate(threadId),
        queuedBody,
        { withSid: true },
      ),
    )), scorecardId);
  },

  // Per-artifact Workspace sidebar chat (durable server-side, cross-device).
  getWorkspaceChat: async (threadId, artifactId) =>
    getJSON(endpoints.workspaceChat(threadId, artifactId), { withSid: true }),

  saveWorkspaceChat: async (threadId, artifactId, messages = []) =>
    putJSON(endpoints.workspaceChat(threadId, artifactId), { messages }, { withSid: true }),

  downloadScorecardPdf: async (threadId, { scorecardId } = {}) => {
    if (!threadId) throw new Error('threadId is required');
    return downloadBinary(endpoints.exportScorecardPdf(threadId, scorecardId || ''));
  },

  downloadScorecardPptx: async (threadId, { scorecardId } = {}) => {
    if (!threadId) throw new Error('threadId is required');
    return downloadBinary(endpoints.exportScorecardPptx(threadId, scorecardId || ''));
  },

  downloadWbsCsv: async (threadId, { scorecardId } = {}) => {
    if (!threadId) throw new Error('threadId is required');
    return downloadBinary(endpoints.exportWbsCsv(threadId, scorecardId || ''));
  },

  downloadWbsXlsx: async (threadId, { scorecardId } = {}) => {
    if (!threadId) throw new Error('threadId is required');
    return downloadBinary(endpoints.exportWbsXlsx(threadId, scorecardId || ''));
  },

  downloadConversationMarkdown: async (threadId) => {
    if (!threadId) throw new Error('threadId is required');
    return downloadBinary(endpoints.exportConversationMarkdown(threadId));
  },

  downloadConversationPdf: async (threadId) => {
    if (!threadId) throw new Error('threadId is required');
    return downloadBinary(endpoints.exportConversationPdf(threadId));
  },

  getEmailAssetRecipient: async () => getJSON(endpoints.emailAssetRecipient),

  requestEmailAssets: async (threadId, { scorecardId = null, outputTypes = [], idempotencyKey } = {}) => {
    if (!threadId) throw new Error('threadId is required');
    return postJSON(endpoints.requestEmailAssets(threadId), {
      scorecard_id: scorecardId || null,
      output_types: outputTypes,
      idempotency_key: idempotencyKey,
    });
  },

  getEmailAssetStatus: async (deliveryId) => {
    if (!deliveryId) throw new Error('deliveryId is required');
    return getJSON(endpoints.emailAssetStatus(deliveryId));
  },

  analyzeDataFile: async ({ file, thread_id, prompt } = {}) => {
    if (!file) throw new Error('file is required');
    const form = new FormData();
    form.append('file', file);
    if (thread_id) form.append('thread_id', thread_id);
    if (prompt) form.append('prompt', prompt);
    return postForm(endpoints.analyzeData, form, { withSid: true, retryable: true });
  },

  // Save an uploaded file server-side so it stays downloadable later from any
  // device. Returns { file_id, name, size, type }.
  persistSessionUpload: async ({ file } = {}) => {
    if (!file) throw new Error('file is required');
    const form = new FormData();
    form.append('file', file);
    return postForm(endpoints.persistUpload, form, { withSid: true, retryable: true });
  },

  // Fetch a previously stored upload and trigger a browser download.
  downloadSessionUpload: async ({ fileId, name } = {}) => {
    if (!fileId) throw new Error('fileId is required');
    const resp = await fetch(endpoints.downloadUpload(fileId), {
      method: 'GET',
      credentials: 'include',
      cache: 'no-store',
      headers: buildAuthHeaders({}, 'GET'),
    });
    if (!resp.ok) {
      await parseErrorResponse(resp);
    }
    const blob = await resp.blob();
    const objectUrl = window.URL.createObjectURL(blob);
    try {
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = name || 'download';
      document.body.appendChild(link);
      link.click();
      link.remove();
    } finally {
      // Revoke a touch later so the click has time to start the download.
      window.setTimeout(() => window.URL.revokeObjectURL(objectUrl), 1500);
    }
    return true;
  },

  uploadBatchIdeas: async (file) => {
    if (!file) throw new Error('file is required');
    const form = new FormData();
    form.append('file', file);
    return postForm(endpoints.batchIdeasUpload, form, { withSid: true, retryable: true });
  },

  getBatchIdeas: async (batchId) =>
    getJSON(endpoints.batchIdeasById(batchId), { withSid: true }),

  rankBatchIdeas: async (batchId, payload = {}) =>
    postJSON(endpoints.batchIdeasRank(batchId), payload, { withSid: true }),

  clarifyIdea: async (batchId, ideaId, answers) =>
    postJSON(endpoints.batchIdeaClarify(batchId, ideaId), { answers }, { withSid: true }),

  promoteIdea: async (batchId, ideaId, payload = {}) =>
    postJSON(endpoints.batchIdeaPromote(batchId, ideaId), payload, { withSid: true }),

  promoteAllIdeas: async (batchId, payload = {}) =>
    postJSON(endpoints.batchIdeasPromoteAll(batchId), payload, { withSid: true }),

  uploadInsightsDataset: async (file) => {
    if (!file) throw new Error('file is required');
    const form = new FormData();
    form.append('file', file);
    return postForm(endpoints.insightsUpload, form, { withSid: true, retryable: true });
  },

  listInsightsDatasets: async () =>
    getJSON(endpoints.insightsDatasets, { withSid: true }),

  analyzeInsightsDataset: async ({ dataset_id, question = '' } = {}) =>
    postJSON(
      endpoints.insightsAnalyze,
      { dataset_id, question: String(question || '').trim() },
      { withSid: true }
    ),

  deleteInsightsDataset: async (datasetId) =>
    del(endpoints.insightsDeleteDataset(datasetId), { withSid: true }),

  listStarters: async () =>
    getJSON(endpoints.starters, { withSid: true }),

  createStarter: async ({ thread_id, name, description = '', is_shared = false } = {}) =>
    postJSON(
      endpoints.starters,
      {
        thread_id,
        name,
        description: String(description || '').trim() || undefined,
        is_shared: Boolean(is_shared),
      },
      { withSid: true }
    ),

  updateStarter: async (starterId, payload = {}) =>
    patchJSON(endpoints.starterById(starterId), payload, { withSid: true }),

  deleteStarter: async (starterId) =>
    del(endpoints.starterById(starterId), { withSid: true }),
  
  async getLevers(threadId) {
    return getJSON(endpoints.getLevers(threadId));
  },

  // Threads bundle
  getThreadBundle: async (threadId, { msg_limit = 50, scn_limit = 50 } = {}) => {
    const result = captureRevision(threadId, await getJSON(
      endpoints.threadBundle(threadId, msg_limit, scn_limit), { withSid: true },
    ));
    (result?.scenarios || []).forEach((scenario) => captureScenarioBasis(null, scenario));
    return result;
  },

  // Score exactly one named queued option. Naming the target lets the client
  // continue through the rest of a queue when one option needs a Retry.
  scoreNext: async (threadId, name = '') =>
    postJSON(endpoints.scoreNext(threadId), { name }, { withSid: true }),

  scoreFresh: async (threadId, { scorecardId, optionKey } = {}) =>
    postJSON(endpoints.scoreNext(threadId), {
      scorecard_id: scorecardId,
      option_key: optionKey,
      force_fresh: true,
    }, { withSid: true }),

  // Score ALL queued ideas in one model pass (the 'build the Excel' path).
  scoreBatch: async (threadId) =>
    postJSON(endpoints.scoreBatch(threadId), {}, { withSid: true }),

  scorecardAssistant: async (threadId, payload = {}) =>
    postJSON(endpoints.scorecardAssistant(threadId), payload, { withSid: true }),

  executionAssistant: async (threadId, payload = {}) =>
    postJSON(endpoints.executionAssistant(threadId), payload, { withSid: true }),

  appendMessages: async (threadId, messages = []) =>
    postJSON(endpoints.appendMessages(threadId), { messages }, { withSid: true }),

  // Public share links. `payload` = { artifact_type, thread_id, scorecard_id?,
  // include_evidence, expires_in_days? }. Preview builds the exact frozen copy
  // without creating a link.
  previewShare: async (payload = {}) =>
    postJSON(`${API_BASE}/api/v1/shares/preview`, payload),
  createShare: async (payload = {}) =>
    postJSON(`${API_BASE}/api/v1/shares`, payload),
  listShares: async (threadId) =>
    getJSON(`${API_BASE}/api/v1/shares${threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ''}`),
  revokeShare: async (linkId) =>
    del(`${API_BASE}/api/v1/shares/${encodeURIComponent(linkId)}`),
  previewDecisionShare: async (payload = {}) =>
    postJSON(`${API_BASE}/api/v1/decision-shares/preview`, payload),
  createDecisionShare: async (payload = {}) =>
    postJSON(`${API_BASE}/api/v1/decision-shares`, payload),
  listDecisionShares: async () =>
    getJSON(`${API_BASE}/api/v1/decision-shares`),
  withdrawDecisionShare: async (shareId) =>
    del(`${API_BASE}/api/v1/decision-shares/${encodeURIComponent(shareId)}`),
  // Owner view of a share link: whether the signed-in viewer may edit the
  // one-pager, and the saved colors/wording/layout.
  getShareManage: async (token) =>
    getJSON(`${API_BASE}/api/v1/shares/manage/${encodeURIComponent(token)}`),
  saveSharePresentation: async (token, presentation) =>
    putJSON(`${API_BASE}/api/v1/shares/manage/${encodeURIComponent(token)}/presentation`, { presentation }),

  // Connector settings
  getConnectorStatus: async () =>
    getJSON(endpoints.connectorStatus, { withSid: true }),

  updateConnectorSettings: async (connectorId, payload = {}) =>
    patchJSON(endpoints.connectorUpdate(connectorId), payload, { withSid: true }),

  checkConnectorSetup: async (connectorId) =>
    getJSON(endpoints.connectorCheck(connectorId), { withSid: true }),

  getThreadPmSync: async (threadId) =>
    getJSON(endpoints.threadPmSync(threadId), { withSid: true }),

  updateThreadPmSync: async (threadId, payload = {}) =>
    upsertJSON(endpoints.threadPmSync(threadId), payload, { withSid: true }),

  setPreferredPmTool: async (threadId, payload = {}) =>
    postJSON(endpoints.threadPreferredPmTool(threadId), payload, { withSid: true }),

  syncThreadWbsToJira: async (threadId) =>
    postJSON(endpoints.threadJiraSync(threadId), {}, { withSid: true }),

  syncThreadWbsToSmartsheet: async (threadId) =>
    postJSON(endpoints.threadSmartsheetSync(threadId), {}, { withSid: true }),

  importThreadFromJira: async (threadId) =>
    postJSON(endpoints.threadJiraImport(threadId), {}, { withSid: true }),

  importThreadFromSmartsheet: async (threadId) =>
    postJSON(endpoints.threadSmartsheetImport(threadId), {}, { withSid: true }),

  listPmSyncBindings: async (threadId, planKey = '') =>
    getJSON(`${endpoints.pmSyncBindings}?thread_id=${encodeURIComponent(threadId)}&plan_key=${encodeURIComponent(planKey || '')}`, { withSid: true }),

  listJiraProjects: async () => getJSON(endpoints.jiraProjects, { withSid: true }),

  listSmartsheetSheets: async () => getJSON(endpoints.smartsheetSheets, { withSid: true }),

  testJiraConnection: async (payload) =>
    postJSON(endpoints.jiraTestConnection, payload, { withSid: true }),

  connectJira: async (payload) =>
    postJSON(endpoints.jiraConnect, payload, { withSid: true }),

  createJiraProject: async (payload) =>
    postJSON(endpoints.jiraProjects, payload, { withSid: true }),

  getPmSyncBinding: async (bindingId) =>
    getJSON(endpoints.pmSyncBinding(bindingId), { withSid: true }),

  previewPmSync: async (threadId, planKey, groupUnderEpics = true) =>
    getJSON(endpoints.pmSyncPreview(threadId, planKey, groupUnderEpics), { withSid: true }),

  createPmSyncBinding: async (payload) =>
    postJSON(endpoints.pmSyncBindings, payload, { withSid: true }),

  syncPmBinding: async (bindingId) =>
    postJSON(endpoints.pmSyncNow(bindingId), {}, { withSid: true }),

  recreateMissingPmLinks: async (bindingId) =>
    postJSON(endpoints.pmSyncRecreateMissing(bindingId), {}, { withSid: true }),

  unlinkPmBinding: async (bindingId) =>
    postJSON(endpoints.pmSyncUnlink(bindingId), {}, { withSid: true }),

  resumePmBinding: async (bindingId) =>
    postJSON(endpoints.pmSyncResume(bindingId), {}, { withSid: true }),

  updatePmSyncBinding: async (bindingId, payload) =>
    patchJSON(endpoints.pmSyncBinding(bindingId), payload, { withSid: true }),
};

// Minimal local persistence
const LS_HISTORY = 'jas_history';
const LS_PROJECTS = 'jas_projects';

export const storage = {
  pushHistory(entry) {
    const arr = storage.getHistory();
    const existingIndex = arr.findIndex(item => item.id === entry.id);
    if (existingIndex > -1) {
      arr[existingIndex] = entry;
    } else {
      arr.unshift(entry);
    }
    localStorage.setItem(LS_HISTORY, JSON.stringify(arr.slice(0, 50)));
  },
  getHistory() {
    try { return JSON.parse(localStorage.getItem(LS_HISTORY)) || []; }
    catch { return []; }
  },
  saveProject(project) {
    const arr = storage.getProjects();
    arr.unshift(project);
    localStorage.setItem(LS_PROJECTS, JSON.stringify(arr.slice(0, 100)));
  },
  getProjects() {
    try { return JSON.parse(localStorage.getItem(LS_PROJECTS)) || []; }
    catch { return []; }
  },
};

export { API_BASE };
