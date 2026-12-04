// ============================================================================
// File: frontend/src/jaspenInterface/Workspace/JaspenWorkspace.jsx
// Purpose: Canvas-style editor for a single artifact (scorecard or trade-off).
//          Opens in its own browser tab via /workspace/:threadId/:scorecardId.
//          Layout: left sidebar = Jaspen chat (scoped to this artifact);
//          center = canvas with renderScorecardCard + inline editable text;
//          footer = Download PDF/PowerPoint / Reset to original.
//
//          v1 / BETA scope: cosmetic edits only (title, headings, narrative,
//          accent color). Analytical fields (scores, risks, recommendations)
//          stay read-only — a rescore is a separate conversation.
// ============================================================================

import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Link, useParams, useNavigate, useSearchParams } from 'react-router-dom';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faArrowLeft, faDownload, faRotateLeft, faPaperPlane, faDiagramProject, faSpinner } from '@fortawesome/free-solid-svg-icons';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

import { Jaspen } from './JaspenClient';
import { authFetch } from '../../shared/auth/http';
import { API_BASE } from '../../config/apiBase';
import TradeoffView from './TradeoffView';
import DecisionConfidenceCard from './DecisionConfidenceCard';
import DecisionImpactReport from './DecisionImpactReport';
import RiskRegister from './RiskRegister';
import './JaspenWorkspace.css';
import ChoicePrompt, { latestConversationTurn, parseChoicePrompt } from './ChoicePrompt';
import GridLayout, { WidthProvider } from 'react-grid-layout';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';
import JaspenExecutionCanvas from './JaspenExecutionCanvas';
import { userMessageWhitespaceStyle } from './messageFormatting';
import { downloadRenderedWorkspacePdf } from './scorecardPdf';
import EmailResultsButton from './EmailResultsButton';
import ShareButton from '../Sharing/ShareButton';
import OnePagerReport from '../Sharing/OnePagerReport';
import { ExecutionPlanBuildFailure, useExecutionPlanBuild } from './useExecutionPlanBuild';
import PmSyncPanel from './PmSyncPanel';
import RecordDecisionPanel from './RecordDecisionPanel';
import { planBelongsToOption, resolvePlanOptionId } from './planOptionIdentity';
import { planChangedByMutation } from './planRefresh';

// Custom scorecard blocks live on a true 12-col grid: drag the handle to move,
// drag the corner to resize to ANY size (not 4 fixed widths). WidthProvider makes
// the grid fill the scorecard card width.
const BlockGrid = WidthProvider(GridLayout);

// Sentinel scorecardId values that route the canvas to a non-scorecard
// artifact view. Keep these in sync with the entry-point links in
// JaspenChat's Session Artifacts dropdown.
const SENTINEL_TRADEOFF = '__tradeoff__';

// One card per criterion, each its own section, so every card can be resized
// and reordered independently. Prefixed because these keys are generated from
// the rubric and must be distinguishable from the static section keys wherever
// layout is merged, serialised, or reset.
const CRITERION_SECTION_PREFIX = 'criterion:';

const SENTINEL_EXECUTION = '__execution__';

// Color palette matched against the chat scorecard's renderScorecardCard.
const COLOR_NAVY = '#0f172a';
const COLOR_ROSE = '#a0036c';
const COLOR_RISK_ORANGE = '#f59e0b';

// Generic placeholders that should never surface as an idea name.
const _GENERIC_TITLES = new Set([
  'baseline analysis', 'baseline', 'jaspen project', 'jaspen analysis',
  'strategy analysis', 'initiative', 'untitled', 'untitled idea',
  'untitled scorecard', 'project',
]);
const _GENERIC_TITLE_PATTERNS = [/^version\s+\d+$/i, /^v\d+$/i, /^scenario\s+[a-z]$/i];

// Default section config for the scorecard canvas section-grid. Defined as a
// module-level const (not state) so it is stable across renders.
// cols is out of 4 — the outer grid uses repeat(4, 1fr)
// 1 = 25%  2 = 50%  3 = 75%  4 = 100%
// Decision Confidence sits directly under the score. "How much should we trust
// this" is the next question after "what is it", and every block below assumes
// an answer to it. Locked for the same reason the score is: it is computed, not
// authored, so it must not be editable as prose.
const DEFAULT_SCORECARD_SECTIONS = [
  { key: 'score',      label: 'Decision Case Strength', cols: 4, locked: true, x: 0, y: 0, w: 12, h: 4 },
  // Holds the briefing only. The criterion detail moved into its own generated
  // sections so each can be resized and reordered, which makes this block much
  // shorter than when it carried the whole report. Auto-sizing grows it if a
  // decision produces a longer summary; it never shrinks, so a size a user has
  // chosen is theirs to keep.
  { key: 'confidence', label: 'Evidence Confidence',  cols: 4, locked: true,  x: 0, y: 4,  w: 12, h: 7 },
  { key: 'executive',  label: 'Executive Summary',    cols: 4, locked: false, x: 0, y: 12, w: 12, h: 5 },
  { key: 'dimensions', label: 'Dimensions',           cols: 4, locked: true,  dimCols: 2, dimOrder: null, x: 0, y: 17, w: 12, h: 8 },
  { key: 'risks',      label: 'Where the Plan Is Exposed', cols: 4, locked: false, x: 0, y: 25, w: 12, h: 8 },
  { key: 'scenario',   label: 'Recommended Scenario', cols: 4, locked: true,  x: 0, y: 33, w: 12, h: 6 },
  // Last, deliberately. Every block above answers "what does the analysis
  // say"; this one answers "what did the analysis change", which is only a
  // meaningful question once the reader has seen the analysis. Locked for the
  // same reason as the score and the confidence report: it is computed, not
  // authored, and must not be editable as prose.
  { key: 'impact',     label: 'Decision Impact',      cols: 4, locked: true,  x: 0, y: 39, w: 12, h: 12 },
];

// The canvas arrangement the user drags into place. Persisted in TWO places on
// purpose: localStorage paints the saved layout on first frame without waiting
// for the bundle, and display_overrides.section_layout is the durable copy that
// follows the user across devices AND lets server-side exports lay the PDF out
// the way the user actually arranged it. localStorage alone is why exported
// layout used to diverge from the screen.
// hUser records that a person chose this height. It has to persist: holding
// it in a ref meant a resize survived the session and was silently discarded
// on the next load, when the computed height took over again.
const _SECTION_LAYOUT_FIELDS = ['x', 'y', 'w', 'h', 'cols', 'dimCols', 'dimOrder', 'collapsed', 'hUser'];

/** Merge a saved layout onto the defaults, keyed by section. Unknown/missing
 *  sections fall back to their default so an older saved layout still opens. */
function _mergeSectionLayout(saved) {
  const rows = Array.isArray(saved) ? saved : [];
  const merged = DEFAULT_SCORECARD_SECTIONS.map((d) => {
    const found = rows.find((p) => p && p.key === d.key);
    return found ? { ...d, ...found } : { ...d, collapsed: false };
  });
  // Saved layouts predate today's section set: one written before Decision
  // Confidence existed carries stale y positions for everything after it, and
  // merging those against current defaults leaves a hole where the newer
  // section was inserted. Re-flowing full-width sections in their saved order
  // removes that class of gap outright, and keeps a user's ORDER, which is the
  // part of a saved layout worth preserving.
  // Generated sections are not in the defaults, so carry saved ones through or
  // every merge would discard a user's arrangement of exactly the cards they
  // arranged.
  rows.forEach((row) => {
    if (row && typeof row.key === 'string' && row.key.startsWith(CRITERION_SECTION_PREFIX)) {
      if (!merged.some((m) => m.key === row.key)) merged.push({ ...row });
    }
  });
  const ordered = merged.slice().sort((a, b) => (a.y || 0) - (b.y || 0) || (a.x || 0) - (b.x || 0));
  let cursor = 0;
  ordered.forEach((section) => {
    if ((section.w || 12) >= 12) {
      section.y = cursor;
      cursor += section.h || 5;
    }
  });
  return merged;
}

/** Strip the layout down to the persisted fields — labels and `locked` come
 *  from the defaults, so storing them would just bloat every save. */
function _serializeSectionLayout(layout) {
  return (Array.isArray(layout) ? layout : []).map((s) => {
    const row = { key: s.key };
    _SECTION_LAYOUT_FIELDS.forEach((f) => {
      if (s[f] !== undefined) row[f] = s[f];
    });
    return row;
  });
}

function _sectionLayoutEqual(a, b) {
  try {
    return JSON.stringify(_serializeSectionLayout(a)) === JSON.stringify(_serializeSectionLayout(b));
  } catch { return false; }
}

function _pickMeaningful(...candidates) {
  for (const c of candidates) {
    const v = String(c || '').trim();
    if (!v) continue;
    if (_GENERIC_TITLES.has(v.toLowerCase())) continue;
    if (_GENERIC_TITLE_PATTERNS.some((re) => re.test(v))) continue;
    return v;
  }
  return null;
}

// Derive a short idea name (≤7 words, natural-break aware) from a chat message.
function _deriveFromMessage(text) {
  if (!text) return null;
  let raw = String(text).trim();
  if (!raw) return null;
  raw = raw.replace(
    /^(goal\s*[:–-]\s*|my goal\s+(is\s+)?[:–-]?\s*|i want to\s+|we want to\s+|we('re| are) (building|launching|creating)\s+|idea\s*[:–-]\s*|let'?s\s+(pivot\s+to\s+|add\s+|change\s+to\s+)|what\s+if\s+we\s+|please\s+score\s+(this|that)?\s*)/i,
    '',
  );
  const firstSentence = raw.split(/[.!?\n]/)[0].trim();
  const cleaned = firstSentence.length > 0 ? firstSentence : raw;
  const words = cleaned.split(/\s+/);
  if (words.length <= 7) return cleaned;
  const BREAKS = new Set(['for', 'to', 'that', 'which', 'and', 'or', 'with', 'in', 'on', 'at', 'by', 'from', 'via', 'using', 'through', 'across', 'into', 'of', 'about', 'between']);
  for (let i = Math.min(6, words.length - 1); i >= 3; i--) {
    if (BREAKS.has(words[i].toLowerCase().replace(/[^a-z]/g, ''))) {
      return words.slice(0, i).join(' ');
    }
  }
  return words.slice(0, 7).join(' ');
}

/**
 * Apply display_overrides on top of a raw scorecard payload. Overrides are
 * purely cosmetic — anything missing falls through to the original value.
 * Generic placeholder names (Baseline Analysis, etc.) are stripped so the
 * canvas always shows a real idea name.
 */
// Criterion narrative is PRESENTATION. It rides on display_overrides for the
// same reason risks and the recommended scenario do: it is qualitative text
// that does not feed the numeric score, so a user may rewrite how a finding
// reads without rewriting the finding.
//
// The separation is the point, and it is enforced structurally rather than by
// convention. Only `rationale` is replaced. Score, evidence grade, weight,
// swing, severity and evidence references all pass through untouched because
// the entry is spread and only that one field is overwritten. Editing wording
// therefore cannot move a number, and a reader can always recover what Jaspen
// actually said.
function applyCriterionNarrative(profile, narrativeOverrides) {
  if (!profile || !narrativeOverrides || typeof narrativeOverrides !== 'object') {
    return profile;
  }
  const criteria = (profile.criteria || []).map((entry) => {
    const override = narrativeOverrides[entry.key];
    const text = override && typeof override === 'object' ? override.rationale : null;
    if (!text || text === entry.rationale) return entry;
    return {
      ...entry,
      rationale: text,
      // Jaspen's own words are kept, not replaced, so "restore original" is
      // always available and the system finding survives the edit.
      _original_rationale: entry.rationale ?? null,
      _edited: true,
      _edited_at: override.edited_at || null,
      _edit_note: override.note || null,
    };
  });
  return { ...profile, criteria };
}

// Risk narrative is PRESENTATION, exactly as criterion narrative is. A person
// may rewrite how a risk reads without rewriting the risk.
//
// Only `risk` and `mitigation` are replaced. Probability, impact, impact
// category, mitigation cost and residual risk are spread through untouched, so
// rewording cannot move a number, and Jaspen's original text is kept rather
// than overwritten so "restore" is always available.
function applyRiskNarrative(risks, narrativeOverrides) {
  if (!Array.isArray(risks) || !narrativeOverrides || typeof narrativeOverrides !== 'object') {
    return risks;
  }
  return risks.map((risk) => {
    const override = risk && risk.id ? narrativeOverrides[risk.id] : null;
    if (!override || typeof override !== 'object') return risk;
    const nextRisk = typeof override.risk === 'string' && override.risk.trim()
      ? override.risk.trim() : risk.risk;
    const nextMitigation = typeof override.mitigation === 'string'
      ? override.mitigation.trim() : risk.mitigation;
    if (nextRisk === risk.risk && nextMitigation === risk.mitigation) return risk;
    return {
      ...risk,
      risk: nextRisk,
      mitigation: nextMitigation,
      _original_risk: risk.risk ?? null,
      _original_mitigation: risk.mitigation ?? null,
      _edited: true,
      _edited_at: override.edited_at || null,
    };
  });
}

function applyOverrides(scorecard, overrides) {
  if (!scorecard) return null;
  const ov = overrides && typeof overrides === 'object' ? overrides : {};
  const meaningfulName = _pickMeaningful(
    ov.title,
    scorecard.name,
    scorecard.project_name,
    scorecard.title,
    scorecard.initiative_name,
  ) || 'Untitled idea';
  return {
    ...scorecard,
    project_name: meaningfulName,
    executive_summary: ov.executive_summary ?? scorecard.executive_summary,
    // Risks + recommended scenario are qualitative narrative — they don't feed
    // the numeric score, so they're manually editable (cosmetic override wins).
    // A narrative override, not an array replacement. The previous override
    // swapped the whole list for plain strings, so one edit destroyed
    // probability, impact, mitigation cost and residual risk for every risk.
    top_risks: applyRiskNarrative(scorecard.top_risks, ov.risk_narrative),
    evidence_profile: applyCriterionNarrative(
      scorecard.evidence_profile, ov.criterion_narrative,
    ),
    recommended_scenario: ov.recommended_scenario ?? scorecard.recommended_scenario,
    _accent_color: ov.accent_color ?? scorecard._accent_color ?? null,
    _display_overrides: ov,
  };
}

// Chat-driven execution-plan creation. Returns true when the user's message
// should trigger an inline plan build instead of a normal chat reply. Two
// paths:
//   1. A direct ask — "build an execution plan", "create the WBS", etc.
//   2. An affirmative ("yes", "do it", "go ahead") *immediately after* the AI
//      offered to build one (we sniff the previous assistant turn for the
//      offer so a bare "yes" in another context doesn't hijack the chat).
const _EXEC_PLAN_NOUN = /(execution plan|exec plan|work breakdown|\bwbs\b|project plan|action plan|implementation plan|delivery plan|roll[- ]?out plan)/i;
const _EXEC_PLAN_VERB = /\b(build|create|generate|make|draft|put together|spin up|give me|map out|lay out|outline|produce|develop)\b/i;
const _AFFIRMATIVE = /^(yes|yep|yeah|yup|sure|ok|okay|please|please do|do it|go ahead|sounds good|let'?s do it|let'?s go|build it|create it|generate it|make it|that works|go for it|absolutely|definitely)\b/i;
function _detectExecPlanIntent(userText, lastAiText) {
  const t = String(userText || '').trim();
  if (!t) return false;
  // Direct ask: a build verb + an execution-plan noun in the same message.
  if (_EXEC_PLAN_VERB.test(t) && _EXEC_PLAN_NOUN.test(t)) return true;
  // Affirmative right after the AI offered a plan.
  if (_AFFIRMATIVE.test(t) && _EXEC_PLAN_NOUN.test(String(lastAiText || ''))) return true;
  return false;
}

// Workspace chat persists per artifact (thread + scorecard/sentinel) in
// localStorage so a hard refresh keeps the conversation. We never persist the
// transient "pending" placeholder turns.
function _chatStorageKey(threadId, scorecardId) {
  return `jw-chat-${threadId}-${scorecardId}`;
}
function _readWorkspaceChat(key) {
  try {
    const saved = localStorage.getItem(key);
    if (!saved) return [];
    const parsed = JSON.parse(saved);
    return Array.isArray(parsed) ? parsed.filter((m) => m && !m.pending) : [];
  } catch { return []; }
}
function _writeWorkspaceChat(key, history) {
  try {
    const durable = (Array.isArray(history) ? history : []).filter((m) => m && !m.pending);
    if (durable.length === 0) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(durable));
  } catch { /* quota / disabled storage — non-fatal */ }
}

// Map the thread's persisted main-conversation messages into the {role,content}
// shape the agent expects. This is the "context that got the user here" — we
// hand the agent the originating conversation so a freshly-loaded workspace
// chat still reasons from the same history the main thread had.
function _originContextFromBundle(bundle, { limit = 24, maxLen = 4000 } = {}) {
  const msgs = Array.isArray(bundle?.messages) ? bundle.messages : [];
  return msgs
    .map((m) => ({
      role: (m?.role === 'user' || m?.sender === 'user') ? 'user' : 'assistant',
      content: String(m?.content ?? m?.text ?? '').trim().slice(0, maxLen),
    }))
    .filter((m) => m.content)
    .slice(-limit);
}

function _workspaceOriginFromBundle(bundle, { threadId, scorecardName, maxRequestLen = 200 } = {}) {
  const clean = (value, maxLen) => String(value || '').replace(/\s+/g, ' ').trim().slice(0, maxLen);
  const firstUserMessage = (Array.isArray(bundle?.messages) ? bundle.messages : []).find(
    (message) => (
      (message?.role === 'user' || message?.sender === 'user') &&
      clean(message?.content ?? message?.text, maxRequestLen)
    ),
  );
  const sessionId = clean(threadId, 120);
  const sessionName = clean(bundle?.thread?.name, 160);
  const openScorecardName = clean(scorecardName, 160);
  const originRequest = clean(firstUserMessage?.content ?? firstUserMessage?.text, maxRequestLen);

  return {
    session_id: sessionId || undefined,
    session_name: sessionName || undefined,
    scorecard_name: openScorecardName || undefined,
    origin_request: originRequest || undefined,
    back_link: sessionId ? `/new?sid=${encodeURIComponent(sessionId)}` : undefined,
  };
}

export default function JaspenWorkspace() {
  const { threadId, scorecardId } = useParams();
  const navigate = useNavigate();
  const { generateExecutionPlan, executionPlanDecisionDialog, executionPlanFailure } = useExecutionPlanBuild();

  // View kind + which idea's execution plan is open. Every idea (scorecard)
  // has its OWN execution plan, so the execution canvas is scoped by
  // ?idea=<scorecardId>. On a scorecard view the "active idea" is the scorecard
  // itself; on the execution canvas it comes from the query string. `artifactId`
  // keys both the per-idea execution chat and the plan storage so ideas never
  // bleed into each other.
  const isTradeoff = scorecardId === SENTINEL_TRADEOFF;
  const isExecution = scorecardId === SENTINEL_EXECUTION;
  const isScorecard = !isTradeoff && !isExecution;
  const [searchParams] = useSearchParams();
  const ideaParam = searchParams.get('idea') || null;
  const execIdeaId = isExecution ? ideaParam : (isScorecard ? scorecardId : null);
  const artifactId = isExecution && ideaParam
    ? `${SENTINEL_EXECUTION}::${ideaParam}`
    : scorecardId;
  const [bundle, setBundle] = useState(null);
  // When the execution plan is opened via the legacy `__execution__` route
  // (no ?idea= in the URL), the server still tells us which idea this plan
  // belongs to via the WBS response's scorecard_id. Capture it so the header
  // can name the idea instead of showing a bare "Execution plan".
  const [resolvedExecScorecardId, setResolvedExecScorecardId] = useState(null);
  const [bundleError, setBundleError] = useState(null);
  const [snapshot, setSnapshot] = useState(null);
  const [recordedDecision, setRecordedDecision] = useState(null);
  const [overrides, setOverrides] = useState({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);
  const [exportError, setExportError] = useState(null);
  const [error, setError] = useState(null);
  const [chatInput, setChatInput] = useState('');
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [executionExporting, setExecutionExporting] = useState(false);
  const [scorecardExporting, setScorecardExporting] = useState(null);
  const emailResultsRef = useRef(null);
  // Element picker for "+ Add block": choose a block TYPE (text / callout / quote).
  const [addBlockMenuOpen, setAddBlockMenuOpen] = useState(false);
  // Two-step delete confirm for custom blocks (the × shouldn't nuke a section in one click).
  const [confirmDeleteBlockId, setConfirmDeleteBlockId] = useState(null);
  // "Saved just now" flash for the force-save button.
  const [savedFlash, setSavedFlash] = useState(false);
  // Per-artifact storage key. The chat is seeded synchronously from localStorage
  // on first render (no empty flash) and re-loaded whenever the artifact key
  // changes (e.g. navigating scorecard → execution in the same mounted view).
  const chatKey = _chatStorageKey(threadId, artifactId);
  const [chatHistory, setChatHistory] = useState(() => _readWorkspaceChat(chatKey));
  const latestChoiceTurn = useMemo(() => latestConversationTurn(chatHistory), [chatHistory]);
  const firstChatLoadRef = useRef(true);
  const skipChatSaveRef = useRef(false);
  const chatSaveTimerRef = useRef(null);
  const chatScrollRef = useRef(null);
  // Auto-grow the workspace composer as the user types (and reset after send).
  const chatComposerRef = useRef(null);
  const chatAbortRef = useRef(null);
  const scorecardExportRef = useRef(null);
  const tradeoffExportRef = useRef(null);
  useEffect(() => {
    const el = chatComposerRef.current;
    if (el) { el.style.height = 'auto'; el.style.height = `${Math.min(el.scrollHeight, 140)}px`; }
  }, [chatInput]);
  const [chatBusy, setChatBusy] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const saveTimerRef = useRef(null);
  const skipNextSaveRef = useRef(true); // first render = freshly loaded, don't save back
  const [sectionLayout, setSectionLayout] = useState(() => {
    try {
      const saved = localStorage.getItem(`jw-layout-${threadId}-${scorecardId}`);
      if (saved) return _mergeSectionLayout(JSON.parse(saved));
    } catch {}
    return DEFAULT_SCORECARD_SECTIONS.map((s) => ({ ...s, collapsed: false }));
  });
  // Guards the one-time adoption of the server-side layout per loaded artifact.
  // Without it the adopt effect and the persist effect would ping-pong.
  const layoutAdoptedRef = useRef(false);
  const dragSectionRef = useRef(null);
  const dragBlockRef = useRef(null);

  const [wbs, setWbs] = useState(null);

  // Execution-plan creation affordance. `buildingPlan` holds the id of the
  // source (scorecard/scenario) currently generating so per-row buttons in
  // the trade-off table can show their own spinner; `null` = idle.
  const [buildingPlan, setBuildingPlan] = useState(null);
  const [failedPlanRequest, setFailedPlanRequest] = useState(null);
  // When a plan already exists for the targeted idea, the backend returns
  // `plan_exists` instead of overwriting. We stash the details here and show a
  // modal that lets the user open the existing plan or generate a fresh one.
  const [planExistsPrompt, setPlanExistsPrompt] = useState(null);

  const openExistingPlan = (scorecardId) => {
    const ideaQS = scorecardId ? `?idea=${encodeURIComponent(scorecardId)}` : '';
    navigate(`/workspace/${threadId}/${SENTINEL_EXECUTION}${ideaQS}`);
  };

  // Generate (and commit) an execution plan from a scorecard or trade-off
  // idea, then open the execution canvas. Provider failure leaves any existing
  // plan unchanged. `source` is a stable key used only to
  // scope the per-button spinner. `force` skips the "plan already exists" gate
  // and regenerates a brand-new plan for the idea.
  const buildExecutionPlan = async ({ source, scorecard_id, scenario_id, force } = {}) => {
    if (buildingPlan) return; // one at a time
    setBuildingPlan(source || scorecard_id || 'plan');
    try {
      const payload = { commit: true };
      if (scorecard_id) payload.scorecard_id = scorecard_id;
      if (scenario_id) payload.scenario_id = scenario_id;
      if (force) payload.force = true;
      const resp = await generateExecutionPlan(threadId, payload);
      if (resp?.cancelled) return;
      setFailedPlanRequest(null);
      // A plan already exists for this idea — let the user choose rather than
      // silently overwriting it.
      if (resp?.plan_exists) {
        setPlanExistsPrompt({
          scorecardId: resp.scorecard_id || scorecard_id || null,
          scorecardName: resp.scorecard_name || '',
          taskCount: Number(resp.task_count || 0),
          onGenerateNew: () => buildExecutionPlan({ source, scorecard_id, scenario_id, force: true }),
        });
        return;
      }
      // Open THIS idea's plan (scoped by ?idea=) so each plan stands alone.
      openExistingPlan(resp?.project_wbs?.scorecard_id || scorecard_id);
    } catch (err) {
      setFailedPlanRequest({ source, scorecard_id, scenario_id, force });
    } finally {
      setBuildingPlan(null);
    }
  };

  // Chat-driven build: generate the plan, then drop an inline sample card into
  // the conversation with an "Open in workspace" action (instead of jumping
  // straight to the execution canvas). `nextHistory` is the conversation up to
  // and including the user's affirmative. Build status belongs to the toolbar
  // and failure band; code never adds plan-build prose to the conversation.
  async function buildExecutionPlanFromChat(nextHistory, abortSignal = null) {
    // Pick a seed: on a scorecard, this card's scorecard; on the trade-off
    // surface, the top-scoring idea (and name it so the user knows which).
    let seed = {};
    let seedLabel = displayTitle;
    if (isScorecard) {
      seed = { scorecard_id: scorecardId };
      seedLabel = _pickMeaningful(
        rendered?.project_name, snapshot?.name, snapshot?.project_name, displayTitle,
      ) || displayTitle;
    } else if (isTradeoff) {
      const top = (tradeoffIdeas || [])
        .map((s) => ({ raw: s, score: Number(s?.jaspen_score || s?.score || 0) }))
        .sort((a, b) => b.score - a.score)[0]?.raw;
      if (top) {
        const sid = String(top?.id || top?.analysis_id || top?.analysisId || '');
        if (sid) seed.scorecard_id = sid;
        const scn = top?.scenario_id || top?.scenarioId;
        if (scn) seed.scenario_id = scn;
        seedLabel = _pickMeaningful(top?.name, top?.project_name, top?.label, top?.title) || seedLabel;
      }
    }

    const buildRequest = {
      source: 'chat',
      scorecard_id: seed.scorecard_id,
      scenario_id: seed.scenario_id,
    };
    setChatHistory(nextHistory);
    _writeWorkspaceChat(chatKey, nextHistory);
    setFailedPlanRequest(null);
    setBuildingPlan(seed.scorecard_id || seed.scenario_id || 'plan');

    try {
      const resp = await generateExecutionPlan(threadId, { ...seed, commit: true }, { abortSignal });
      if (resp?.cancelled) {
        return;
      }
      if (resp?.plan_exists) {
        setPlanExistsPrompt({
          scorecardId: resp.scorecard_id || seed.scorecard_id || null,
          scorecardName: resp.scorecard_name || seedLabel,
          taskCount: Number(resp.task_count || 0),
          onGenerateNew: async () => {
            setChatBusy(true);
            setFailedPlanRequest(null);
            setBuildingPlan(seed.scorecard_id || seed.scenario_id || 'plan');
            try {
              const forced = await generateExecutionPlan(threadId, { ...seed, commit: true, force: true });
              if (forced?.cancelled) return;
              const fWbs = forced?.project_wbs || forced?.wbs || forced || {};
              const fTasks = Array.isArray(fWbs?.tasks) ? fWbs.tasks : [];
              setChatHistory((prev) => {
                const updated = [...prev, {
                  role: 'ai',
                  text: '',
                  execPlan: { label: seedLabel, tasks: fTasks.slice(0, 6), total: fTasks.length, scorecardId: seed.scorecard_id || null },
                }];
                _writeWorkspaceChat(chatKey, updated);
                return updated;
              });
            } catch {
              setFailedPlanRequest({ ...buildRequest, force: true });
            } finally {
              setBuildingPlan(null);
              setChatBusy(false);
            }
          },
        });
        return;
      }
      const planWbs = resp?.project_wbs || resp?.wbs || resp || {};
      const tasks = Array.isArray(planWbs?.tasks) ? planWbs.tasks : [];
      const generatedHistory = [...nextHistory, {
        role: 'ai',
        text: '',
        execPlan: { label: seedLabel, tasks: tasks.slice(0, 6), total: tasks.length, scorecardId: seed.scorecard_id || null },
      }];
      setChatHistory(generatedHistory);
      _writeWorkspaceChat(chatKey, generatedHistory);
    } catch {
      if (!abortSignal?.aborted) setFailedPlanRequest(buildRequest);
    } finally {
      setBuildingPlan(null);
      setChatBusy(false);
    }
  }

  // Fetch the artifact on mount. ALWAYS pull the bundle in parallel — even
  // when the focused endpoint succeeds — because the bundle carries the
  // chat messages we need for sensible title fallback when the scorecard
  // payload has a generic 'Baseline Analysis' name.
  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError(null);

      let target = null;
      let ov = {};

      // Always fetch the bundle in parallel (cheap-ish and gives us messages
      // for title fallback + the snapshot list for the tradeoff view).
      // Track bundle errors so the Trade-off view can surface them instead
      // of showing the misleading "Score an idea" empty state when the
      // real issue was a failed fetch.
      const bundlePromise = Jaspen.fetchBundle(threadId).catch((e) => {
        console.warn('[Workspace] bundle fetch failed:', e);
        setBundleError(String(e?.message || e || 'fetch failed'));
        return null;
      });

      // For scorecard artifacts, also fetch the focused endpoint for fast
      // first paint + authoritative overrides.
      let focusedPromise = Promise.resolve(null);
      if (isScorecard) {
        focusedPromise = Jaspen.getScorecardForWorkspace(threadId, scorecardId).catch((e) => {
          console.warn('[Workspace] focused scorecard fetch failed:', e);
          return null;
        });
      }

      // For execution artifacts, the WBS lives on a separate endpoint
      // (the bundle's project_wbs can lag for legacy threads). Hit
      // /threads/:tid/wbs directly so the canvas always sees the latest.
      let wbsPromise = Promise.resolve(null);
      if (isExecution) {
        // Scope to the open idea so each plan stands on its own. The server
        // also records this as the thread's active plan so the chat agent's
        // WBS mutation tools edit THIS idea, not another.
        wbsPromise = Jaspen.getThreadWbs(threadId, execIdeaId).catch((e) => {
          console.warn('[Workspace] WBS fetch failed (non-fatal):', e);
          return null;
        });
      }

      const [b, focused, wbsResp] = await Promise.all([bundlePromise, focusedPromise, wbsPromise]);
      if (cancelled) return;

      if (b) setBundle(b);
      // Server-side getThreadWbs is authoritative AND scoped to the open idea
      // (?scorecard_id). When we asked for a specific idea, trust that response
      // even when it's empty — falling back to the bundle's project_wbs here
      // would leak ANOTHER idea's plan (the bundle only carries the legacy
      // thread-level mirror, not this idea's plan). The bundle fallback is only
      // for legacy threads where we didn't scope by idea at all.
      // Record which idea the server says this plan belongs to (works even
      // on the legacy __execution__ route with no ?idea= in the URL).
      const respScorecardId = wbsResp?.scorecard_id ? String(wbsResp.scorecard_id) : null;
      setResolvedExecScorecardId(respScorecardId);
      // Canonicalize the URL: if we landed on the bare `__execution__` route
      // (no ?idea=) but the server knows which idea this plan belongs to, swap
      // to the idea-scoped URL. This keeps the per-idea chat key stable so the
      // conversation never splits between the bare and idea-scoped routes.
      if (!cancelled && isExecution && !ideaParam && respScorecardId) {
        navigate(
          `/workspace/${threadId}/${SENTINEL_EXECUTION}?idea=${encodeURIComponent(respScorecardId)}`,
          { replace: true }
        );
        return;
      }
      const respWbs = wbsResp?.project_wbs;
      const respHasTasks = respWbs && Array.isArray(respWbs.tasks) && respWbs.tasks.length > 0;
      if (respHasTasks) {
        setWbs(respWbs);
      } else if (execIdeaId && wbsResp && ('project_wbs' in wbsResp)) {
        // Idea explicitly requested — honor its (possibly empty) plan, no bleed.
        setWbs(respWbs || { name: 'Execution WBS', tasks: [] });
      } else if (b?.project_wbs && Array.isArray(b.project_wbs.tasks) && b.project_wbs.tasks.length > 0) {
        setWbs(b.project_wbs);
      } else if (respWbs) {
        setWbs(respWbs);
      }

      if (focused) {
        target = focused.scorecard || null;
        if (focused.display_overrides && typeof focused.display_overrides === 'object') {
          ov = focused.display_overrides;
        }
      }

      // For scorecards, fall back to the bundle's snapshot list if focused
      // endpoint didn't return a target.
      if (isScorecard && !target && b) {
        const snapshots = Array.isArray(b.scorecard_snapshots) ? b.scorecard_snapshots : [];
        target = snapshots.find(
          (s) => String(s?.id || s?.analysis_id || '') === String(scorecardId)
        ) || b.current_scorecard || b.baseline_scorecard || null;
        if (target?.display_overrides && typeof target.display_overrides === 'object' && Object.keys(ov).length === 0) {
          ov = target.display_overrides;
        }
      }

      setSnapshot(target);
      setRecordedDecision(focused?.recorded_decision || null);
      skipNextSaveRef.current = true;
      // A freshly loaded artifact may carry a server-side layout; let the adopt
      // effect below run once for it.
      layoutAdoptedRef.current = false;
      setOverrides(ov || {});

      if (isScorecard && !target) {
        setError(`Couldn't load this scorecard. Check that it exists in this thread.`);
      } else {
        setError(null);
      }
      setLoading(false);
    }
    void load();
    return () => { cancelled = true; };
  }, [threadId, scorecardId, isScorecard, execIdeaId]);

  // Load this artifact's chat. The server is the source of truth (durable,
  // cross-device); the localStorage cache is only an instant-paint buffer that
  // covers the window before the server responds and offline reloads. On key
  // change we first paint from the cache, then reconcile with the server.
  useEffect(() => {
    let cancelled = false;

    // Paint the cache immediately on key change (the first render already did
    // this via the lazy useState initializer). Flag it as a load so the save
    // effect doesn't echo stale data back under the new key.
    if (!firstChatLoadRef.current) {
      skipChatSaveRef.current = true;
      setChatHistory(_readWorkspaceChat(chatKey));
    }
    firstChatLoadRef.current = false;

    (async () => {
      try {
        const resp = await Jaspen.getWorkspaceChat(threadId, artifactId);
        if (cancelled) return;
        const serverMsgs = Array.isArray(resp?.messages) ? resp.messages : [];
        // Adopt the server copy when it has content, or when we have no local
        // turns to lose. If the server is empty but the cache holds unsynced
        // turns (e.g. a prior save failed), keep them — the save effect will
        // push them up and make the server consistent.
        const local = _readWorkspaceChat(chatKey);
        if (serverMsgs.length > 0 || local.length === 0) {
          skipChatSaveRef.current = true;
          setChatHistory(serverMsgs);
          _writeWorkspaceChat(chatKey, serverMsgs);
        }
      } catch (e) {
        console.warn('[Workspace] workspace-chat load failed (using local cache):', e);
      }
    })();

    return () => { cancelled = true; };
  }, [chatKey, threadId, artifactId]);

  // Persist on every change: write the local cache immediately (instant,
  // offline-resilient) and debounce a save to the server (authoritative).
  useEffect(() => {
    if (skipChatSaveRef.current) { skipChatSaveRef.current = false; return; }
    _writeWorkspaceChat(chatKey, chatHistory);
    if (chatSaveTimerRef.current) clearTimeout(chatSaveTimerRef.current);
    const durable = chatHistory.filter((m) => m && !m.pending);
    chatSaveTimerRef.current = setTimeout(() => {
      Jaspen.saveWorkspaceChat(threadId, artifactId, durable).catch((e) => {
        console.warn('[Workspace] workspace-chat save failed (kept in local cache):', e);
      });
    }, 600);
    return () => { if (chatSaveTimerRef.current) clearTimeout(chatSaveTimerRef.current); };
  }, [chatHistory, chatKey, threadId, artifactId]);

  // Pin the sidebar chat to the most recent message. Execution/trade-off pages
  // lay out more async canvas content than scorecards, so scroll after layout
  // and again shortly after paint to avoid landing on the oldest turn.
  useLayoutEffect(() => {
    const el = chatScrollRef.current;
    if (!el) return undefined;
    const frames = [];
    const timeouts = [];
    const scrollToBottom = () => {
      el.scrollTop = el.scrollHeight;
    };
    frames.push(requestAnimationFrame(() => {
      scrollToBottom();
      frames.push(requestAnimationFrame(scrollToBottom));
    }));
    [0, 80, 180, 400, 800].forEach((delay) => {
      timeouts.push(window.setTimeout(scrollToBottom, delay));
    });
    return () => {
      frames.forEach((frame) => cancelAnimationFrame(frame));
      timeouts.forEach((timeout) => window.clearTimeout(timeout));
    };
  }, [chatHistory, sidebarOpen, isExecution, isTradeoff, loading]);

  const stopWorkspaceChat = useCallback(() => {
    try {
      chatAbortRef.current?.abort();
    } catch (_) { /* no-op */ }
    chatAbortRef.current = null;
    setChatBusy(false);
    setChatHistory((prev) => {
      if (!Array.isArray(prev) || prev.length === 0) return prev;
      const next = prev.slice();
      const last = next[next.length - 1];
      if (last?.pending) {
        next[next.length - 1] = {
          ...last,
          text: String(last.text || '').trim() || 'Stopped.',
          pending: false,
        };
      }
      return next;
    });
  }, []);

  // Force-save: flush the pending override save immediately (the "Save" button).
  // Some users want the reassurance of an explicit save even though edits auto-save.
  const flushSave = useCallback(async () => {
    if (!threadId || !scorecardId || !isScorecard) return;
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    try {
      setSaving(true);
      setSaveError(null);
      await Jaspen.patchScorecardOverrides(threadId, scorecardId, overrides);
      setSavedFlash(true);
      window.setTimeout(() => setSavedFlash(false), 1800);
    } catch (e) {
      setSaveError(String(e?.message || e || 'Failed to save'));
    } finally {
      setSaving(false);
    }
  }, [threadId, scorecardId, isScorecard, overrides]);

  // Debounced auto-save: any change to overrides is persisted ~500ms later.
  useEffect(() => {
    if (skipNextSaveRef.current) {
      skipNextSaveRef.current = false;
      return;
    }
    // Trade-off and execution routes use sentinel ids rather than Scorecard
    // rows. Cosmetic overrides belong to an individual scorecard only; trying
    // to persist a sentinel produces a visible 404 in an otherwise healthy
    // comparison view.
    if (!threadId || !scorecardId || !isScorecard) return;
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    saveTimerRef.current = window.setTimeout(async () => {
      try {
        setSaving(true);
        setSaveError(null);
        await Jaspen.patchScorecardOverrides(threadId, scorecardId, overrides);
      } catch (e) {
        setSaveError(String(e?.message || e || 'Failed to save'));
      } finally {
        setSaving(false);
      }
    }, 500);
    return () => { if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current); };
  }, [overrides, threadId, scorecardId, isScorecard]);

  // Adopt the server-side layout once per loaded artifact. The server copy wins
  // over localStorage because it is the one that followed the user here from
  // another browser or device.
  useEffect(() => {
    if (layoutAdoptedRef.current) return;
    const saved = overrides?.section_layout;
    if (!Array.isArray(saved) || saved.length === 0) return;
    layoutAdoptedRef.current = true;
    setSectionLayout((prev) => {
      const next = _mergeSectionLayout(saved);
      return _sectionLayoutEqual(prev, next) ? prev : next;
    });
  }, [overrides]);

  // Persist the arrangement to BOTH stores. localStorage is the instant-paint
  // cache; display_overrides.section_layout rides the existing debounced
  // override auto-save and is what exports read.
  useEffect(() => {
    if (!threadId || !scorecardId || !isScorecard) return;
    try {
      localStorage.setItem(`jw-layout-${threadId}-${scorecardId}`, JSON.stringify(sectionLayout));
    } catch {}
    // Wait for the bundle before touching overrides. Otherwise the debounced
    // save could PATCH a layout derived from localStorage over the server's
    // copy before that copy has even arrived.
    if (loading) return;
    setOverrides((prev) => {
      const current = prev && typeof prev === 'object' ? prev : {};
      if (_sectionLayoutEqual(current.section_layout, sectionLayout)) return current;
      return { ...current, section_layout: _serializeSectionLayout(sectionLayout) };
    });
    // `loading` belongs here: when it flips false this re-runs once and lifts a
    // browser-only layout up to the server for cards saved before layout was
    // persisted. If the layout already matches, the merge no-ops and no PATCH
    // is issued.
  }, [sectionLayout, threadId, scorecardId, loading, isScorecard]);

  const rendered = useMemo(() => applyOverrides(snapshot, overrides), [snapshot, overrides]);
  // The one-pager scorecard: built from the live card with Workspace's
  // cosmetic overrides applied, plus the owner's saved report edits.
  // ?view=classic keeps the previous card canvas reachable as a fallback.
  const classicCanvas = searchParams.get('view') === 'classic';
  const onePagerMode = isScorecard && !classicCanvas;
  const [reportEditing, setReportEditing] = useState(false);
  const workspaceReportSnapshot = useMemo(() => ({
    scorecard: rendered || {},
    ...(recordedDecision ? { recorded_decision: recordedDecision } : {}),
    context: {
      ...(bundle?.strategy_objective ? { strategy_objective: bundle.strategy_objective } : {}),
      ...(bundle?.decision_kit || rendered?.decision_kit ? { decision_kit: bundle?.decision_kit || rendered?.decision_kit } : {}),
      ...(Array.isArray(bundle?.report_data_sources) && bundle.report_data_sources.length
        ? { data_sources: bundle.report_data_sources }
        : {}),
    },
    presentation: overrides?.report_presentation || {},
  }), [rendered, recordedDecision, bundle?.strategy_objective, bundle?.decision_kit, bundle?.report_data_sources, overrides?.report_presentation]);
  const workspaceNotes = useMemo(() => (
    (Array.isArray(overrides?.custom_blocks) ? overrides.custom_blocks : [])
      .map((block) => ({ id: block.id, heading: String(block.heading || '').trim(), body: String(block.body || '').trim() }))
      .filter((block) => block.heading || block.body)
  ), [overrides?.custom_blocks]);

  // Reversal across the option set, computed server-side. It cannot come from
  // the selected scorecard because no single card can see its peers, so it
  // travels with the bundle instead. Null with fewer than two options, which
  // is correct: there is nothing to overtake.
  const decisionExposure = bundle?.decision_exposure || null;
  const [acceptedExposures, setAcceptedExposures] = useState([]);

  useEffect(() => {
    if (!threadId || !isScorecard) return undefined;
    let cancelled = false;
    Jaspen.getAcceptedExposures(threadId)
      .then((data) => {
        if (!cancelled) setAcceptedExposures(
          Array.isArray(data?.accepted_exposures) ? data.accepted_exposures : [],
        );
      })
      .catch(() => { if (!cancelled) setAcceptedExposures([]); });
    return () => { cancelled = true; };
  }, [threadId, isScorecard]);

  const acceptRiskExposure = useCallback(async (risk, note) => {
    const data = await Jaspen.acceptExposure(threadId, {
      kind: 'risk', option_name: scorecardId, target_key: risk.id, note,
    });
    const accepted = data?.accepted_exposure;
    if (accepted) {
      setAcceptedExposures((current) => (
        current.some((item) => item?.id === accepted.id) ? current : [...current, accepted]
      ));
    }
    return accepted;
  }, [threadId, scorecardId]);

  // Section sizing is predicted from content, not measured after render. An
  // earlier version measured each section and wrote a height back into the
  // grid, but the grid reports its own layout on every change and that write
  // back always won, so the measured size silently never applied. Prediction
  // has no such race. See estimateCriterionRows below.
  //

  // Ensure a section exists for every weighted criterion, appended below the
  // rest so a first render has a sensible arrangement. Existing sections are
  // never repositioned: once a user has moved one, the layout is theirs.
  // Each criterion is its own card, sized from what it will actually render.
  // Prediction rather than measurement: writing a measured height into state
  // loses, because the grid reports its own layout on every change and that
  // write-back overwrites it.
  function estimateCriterionRows(entry) {
    let rows = 5 + (entry.evidence_references || []).length;
    if ((entry.evidence_references || []).length) rows += 1;
    if (entry.confidence !== 'high') rows += 1;
    if (entry.resolution) rows += 2;
    if (entry.swing > 0 || entry.evidenced === false) rows += 5;
    return Math.max(4, rows);
  }

  const criterionSpecs = useMemo(
    () => (rendered?.evidence_profile?.criteria || []).map((c) => ({
      key: c.key,
      rows: estimateCriterionRows(c),
    })),
    [rendered],
  );

  // Ensure a card exists for every weighted criterion. Appended below whatever
  // is already placed, and existing cards are never repositioned: once a user
  // has moved one, the arrangement is theirs.
  useEffect(() => {
    if (!criterionSpecs.length) return;
    setSectionLayout((prev) => {
      const existing = new Set(prev.map((s) => s.key));
      const missing = criterionSpecs.filter(
        (spec) => !existing.has(`${CRITERION_SECTION_PREFIX}${spec.key}`),
      );
      if (!missing.length) return prev;
      let y = prev.reduce((max, s) => Math.max(max, (s.y || 0) + (s.h || 0)), 0);
      const added = missing.map((spec) => {
        const section = {
          key: `${CRITERION_SECTION_PREFIX}${spec.key}`,
          label: 'Criterion',
          cols: 4,
          locked: true,
          x: 0,
          y,
          w: 12,
          h: spec.rows,
          collapsed: false,
        };
        y += spec.rows;
        return section;
      });
      return [...prev, ...added];
    });
  }, [criterionSpecs]);

  // The briefing alone, so it is short.
  const confidenceRows = 8;

  // Reported by the Decision Impact card itself (see its onMeasure). Converted
  // to grid rows with the grid's own rowHeight/margin, plus two rows for the
  // section's header and padding. A height the user drags still wins: hUser is
  // checked before this is consulted.
  const [impactRows, setImpactRows] = useState(12);
  const measureImpact = useCallback((px) => {
    const rows = Math.min(60, Math.max(8, Math.ceil((px + 16) / 44) + 2));
    setImpactRows((prev) => (prev === rows ? prev : rows));
  }, []);

  // The risk register, sized from what it renders. Each risk carries a
  // description, a row of levels, and usually a mitigation, so a register is
  // several times the height of the sentence list it replaced.
  // Height for the risk section, from what each row will ACTUALLY render.
  //
  // The old estimate charged a flat 4 rows per risk (6 with a mitigation),
  // which assumed every risk arrives fully populated. Real scoring often
  // returns a bare description with no probability, impact, mitigation or
  // residual, and RiskRegister renders nothing for the fields that are absent.
  // A one-sentence risk was therefore given the space of a complete register
  // entry, leaving the empty band below the content.
  //
  // Each part is counted only when the row will draw it.
  const riskRows = useMemo(() => {
    const risks = Array.isArray(rendered?.top_risks) ? rendered.top_risks : [];
    // "No risks recorded for this decision." is a single line.
    if (!risks.length) return 3;
    // The ordering-basis line above the list.
    return risks.reduce((total, risk) => {
      const hasPosition = Boolean(
        risk?.probability || risk?.residual_risk ||
        risk?.impact_dollars || risk?.impact,
      );
      return total
        + 2                                  // the description itself
        + (hasPosition ? 1 : 0)              // the chip row
        + (risk?.mitigation ? 2 : 0);        // the mitigation block
    }, 2);
  }, [rendered]);



  // Resolve the display title for THIS specific artifact. Priority:
  // override → meaningful scorecard fields → first user message in the
  // thread bundle. Never falls back to "Untitled idea" when the thread
  // has any user message to draw from.
  const displayTitle = useMemo(() => {
    // Sentinel artifact types: distinct top-bar titles
    if (scorecardId === SENTINEL_TRADEOFF) {
      const count = Array.isArray(bundle?.scorecard_snapshots) ? bundle.scorecard_snapshots.length : 0;
      return count > 0 ? `Trade-off · ${count} ideas` : 'Trade-off';
    }
    if (scorecardId === SENTINEL_EXECUTION) {
      return 'Execution Plan';
    }

    const ov = overrides && typeof overrides === 'object' ? overrides : {};
    const fromScorecard = _pickMeaningful(
      ov.title,
      snapshot?.name,
      snapshot?.project_name,
      snapshot?.title,
      snapshot?.initiative_name,
    );
    if (fromScorecard) return fromScorecard;

    const msgs = Array.isArray(bundle?.messages) ? bundle.messages : [];
    const firstUser = msgs.find(
      (m) => (m?.role === 'user' || m?.sender === 'user') &&
        String(m?.content || m?.text || '').trim().length > 0,
    );
    const fromMessage = _deriveFromMessage(firstUser?.content || firstUser?.text);
    if (fromMessage) return fromMessage;

    return 'Untitled idea';
  }, [snapshot, overrides, bundle, scorecardId]);

  // Synthesize the Trade-off comparison list ONCE so both the canvas render
  // and the sidebar chat's view_context see the exact same set of ideas. This
  // is the fix for "the trade-off chat thinks there's only one scorecard" —
  // the UI builds 3 ideas from snapshots/baseline/current/scenarios, and we
  // now hand that same list to the agent as authoritative.
  const tradeoffIdeas = useMemo(() => {
    const list = [];
    const known = new Set();
    const seed = (s, label, isBaseline) => {
      if (!s || typeof s !== 'object') return;
      const id = String(
        s.id || s.analysis_id || s.analysisId ||
        (isBaseline ? 'baseline' : `card_${list.length}`)
      );
      if (known.has(id)) return;
      known.add(id);
      list.push({
        ...s,
        id,
        analysis_id: s.analysis_id || id,
        label: s.label || label,
        isBaseline: Boolean(isBaseline || s.isBaseline),
      });
    };
    (Array.isArray(bundle?.scorecard_snapshots) ? bundle.scorecard_snapshots : [])
      .forEach((s, i) => seed(s, s?.label || `Version ${i + 1}`, s?.isBaseline));
    seed(bundle?.baseline_scorecard, 'Baseline', true);
    seed(bundle?.current_scorecard, 'Current', false);
    (Array.isArray(bundle?.scenarios) ? bundle.scenarios : []).forEach((entry, i) => {
      const inner = entry?.result || entry?.scorecard || entry?.analysis_result;
      if (!inner || typeof inner !== 'object') return;
      seed(
        { ...inner, label: inner.label || entry?.label || `Scenario ${i + 1}` },
        entry?.label || `Scenario ${i + 1}`,
        false,
      );
    });
    return list;
  }, [bundle]);

  // The idea whose execution plan is open (?idea=). Resolved from the same
  // de-duped snapshot list the trade-off table uses, so the execution header
  // names THIS idea (title + score) instead of always the baseline/winner.
  const execIdeaSnap = useMemo(() => {
    if (!isExecution) return null;
    // Prefer the explicit ?idea= from the URL; otherwise fall back to the
    // idea the server attributed this plan to (legacy __execution__ route).
    const lookupId = execIdeaId || resolvedExecScorecardId;
    if (!lookupId) return null;
    return (tradeoffIdeas || []).find(
      (s) => String(s?.id || s?.analysis_id || '') === String(lookupId)
    ) || null;
  }, [isExecution, execIdeaId, resolvedExecScorecardId, tradeoffIdeas]);

  const score = Number(rendered?.jaspen_score || 0);
  const ringColor = rendered?._accent_color || '#a0036c';
  const category = score >= 80
    ? 'Well supported'
    : score >= 60
      ? 'Promising — validate gaps'
      : score >= 40
        ? 'Not ready to commit'
        : 'Insufficient support';

  // Recommended scenario (first recommendation that has actionable text)
  const recs = Array.isArray(rendered?.recommendations) ? rendered.recommendations : [];
  const nextSteps = Array.isArray(rendered?.next_steps) ? rendered.next_steps : [];
  const recommendedScenario = (() => {
    // Manual override wins — the user can hand-edit the recommended scenario.
    if (rendered?.recommended_scenario) return rendered.recommended_scenario;
    if (recs[0]) {
      if (typeof recs[0] === 'string') return recs[0];
      if (recs[0]?.text) return recs[0].text;
      if (recs[0]?.action) return recs[0].action;
    }
    if (nextSteps[0] && typeof nextSteps[0] === 'string') return nextSteps[0];
    return null;
  })();

  // Pixel-exact copy: hand the canvas to the browser's own print pipeline and
  // let the user save it as PDF. This is the one path that renders the REAL
  // DOM — no html2canvas clone, so it can't lose text inside flex/scroll
  // regions the way the screenshot exporter did in Safari (see 34a13f26).
  // The @media print rules below do the work, so a plain Cmd/Ctrl+P produces
  // the same result as this menu item.
  function printScorecard() {
    window.print();
  }

  // Set or remove a single cosmetic override. Auto-save fires from the
  // useEffect above on the next tick (debounced).
  // Download the current scorecard in the two supported customer formats.
  async function downloadExport(format, ext, label) {
    if (scorecardExporting) return;
    setScorecardExporting(format);
    setExportError(null);
    try {
      // Trade-off PDFs are generated from the comparison surface because
      // there is no server-side trade-off document. Scorecard PDFs use the
      // deterministic server renderer: browser DOM screenshots can preserve
      // the card borders while silently dropping text inside flex/scroll
      // regions (notably in Safari).
      if (format === 'pdf' && isTradeoff) {
        await downloadRenderedWorkspacePdf(
          tradeoffExportRef.current,
          displayTitle,
          { kind: 'tradeoff' },
        );
        return;
      }
      const url = `${API_BASE}/api/v1/export/threads/${encodeURIComponent(threadId)}/scorecard/${format}?scorecard_id=${encodeURIComponent(scorecardId)}`;
      const res = await authFetch(url);
      if (!res.ok) {
        let msg = `${label} export failed.`;
        try { const j = await res.json(); if (j?.error) msg = j.error; } catch { /* not json */ }
        setExportError(msg);
        return;
      }
      const blob = await res.blob();
      const cd = res.headers.get('Content-Disposition') || '';
      const m = cd.match(/filename="?([^"]+)"?/);
      const fname = (m && m[1]) || `scorecard.${ext}`;
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl; a.download = fname;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(objUrl), 1500);
    } catch {
      setExportError(`${label} export failed.`);
    } finally {
      setScorecardExporting(null);
    }
  }

  async function downloadExecutionExport() {
    if (executionExporting) return;
    setExecutionExporting(true);
    try {
      const activeScorecardId = execIdeaId || resolvedExecScorecardId || undefined;
      const result = await Jaspen.downloadWbsXlsx(threadId, { scorecardId: activeScorecardId });
      const blob = result?.blob;
      if (!(blob instanceof Blob)) throw new Error('The export did not return a file.');
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = result?.filename || 'jaspen-execution-plan.xlsx';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
    } catch (error) {
      setSaveError(error?.message || 'Excel export failed.');
    } finally {
      setExecutionExporting(false);
    }
  }

  // Criterion wording edits. Presentation only, by construction: these write
  // into display_overrides.criterion_narrative and applyCriterionNarrative
  // replaces nothing but `rationale`. The score, grade, weight, exposure and
  // evidence references are never reachable from here, which is what makes it
  // safe to let a user rewrite how a finding reads.
  function setCriterionNarrative(criterionKey, text) {
    const clean = String(text || '').trim();
    setOverrides((prev) => {
      const narrative = { ...(prev.criterion_narrative || {}) };
      if (!clean) {
        delete narrative[criterionKey];
      } else {
        narrative[criterionKey] = {
          ...(narrative[criterionKey] || {}),
          rationale: clean,
          edited_at: new Date().toISOString(),
        };
      }
      const next = { ...prev };
      if (Object.keys(narrative).length) {
        next.criterion_narrative = narrative;
      } else {
        delete next.criterion_narrative;
      }
      return next;
    });
  }

  function restoreCriterionNarrative(criterionKey) {
    setCriterionNarrative(criterionKey, '');
  }

  // Risk wording edits. Presentation only, by the same construction as the
  // criterion handlers: these write into display_overrides.risk_narrative and
  // applyRiskNarrative replaces nothing but the description and mitigation.
  function setRiskNarrative(riskId, draft) {
    if (!riskId) return;
    const risk = String(draft?.risk || '').trim();
    const mitigation = String(draft?.mitigation || '').trim();
    setOverrides((prev) => {
      const narrative = { ...(prev.risk_narrative || {}) };
      if (!risk && !mitigation) {
        delete narrative[riskId];
      } else {
        narrative[riskId] = { risk, mitigation, edited_at: new Date().toISOString() };
      }
      const next = { ...prev };
      if (Object.keys(narrative).length) next.risk_narrative = narrative;
      else delete next.risk_narrative;
      return next;
    });
  }

  function restoreRiskNarrative(riskId) {
    setRiskNarrative(riskId, { risk: '', mitigation: '' });
  }

  // Report edits save immediately and only then apply, so the editor can show
  // a refusal in place and a refused edit never rides along with later saves.
  const saveReportPresentation = async (presentation) => {
    const next = { ...overrides, report_presentation: presentation };
    if (saveTimerRef.current) window.clearTimeout(saveTimerRef.current);
    await Jaspen.patchScorecardOverrides(threadId, scorecardId, next);
    skipNextSaveRef.current = true;
    setSaveError(null);
    setOverrides(next);
  };

  function setOverride(key, value) {
    setOverrides((prev) => {
      const next = { ...prev };
      if (value === null || value === undefined || value === '') {
        delete next[key];
      } else {
        next[key] = value;
      }
      return next;
    });
  }

  async function resetOverrides() {
    // Warn: reset is destructive — it removes added sections AND all formatting.
    const ok = window.confirm(
      'Reset this scorecard to the original?\n\n'
      + 'This will DELETE any sections you added and reset ALL formatting — section '
      + 'sizes, order, brand color, and any edited text. This cannot be undone.'
    );
    if (!ok) return;
    skipNextSaveRef.current = true; // we'll do the save ourselves to clear remote
    setOverrides({});
    // Also reset the built-in section layout (sizes / order / collapse). It is
    // cached in localStorage for instant paint, so clear both copies.
    layoutAdoptedRef.current = true; // don't re-adopt the layout we're clearing
    setSectionLayout(DEFAULT_SCORECARD_SECTIONS.map((s) => ({ ...s, collapsed: false })));
    try { localStorage.removeItem(`jw-layout-${threadId}-${scorecardId}`); } catch {}
    try {
      setSaving(true);
      // Pass nulls for each known key so the backend removes them — INCLUDING
      // custom_blocks, so added sections don't reappear on reload.
      await Jaspen.patchScorecardOverrides(threadId, scorecardId, {
        title: null, subtitle: null, executive_summary: null,
        accent_color: null, theme: null, narrative: null,
        top_risks: null, recommended_scenario: null,
        custom_blocks: null, section_layout: null,
      });
    } catch (e) {
      setSaveError(String(e?.message || e || 'Failed to reset'));
    } finally {
      setSaving(false);
    }
  }

  async function sendChat(overrideText) {
    // overrideText is a string when a choice-prompt option is clicked; otherwise
    // this is a normal send (onClick passes an event, which we ignore).
    const text = (typeof overrideText === 'string' ? overrideText : chatInput).trim();
    if (!text || chatBusy) return;
    // Optimistic user message
    const userTurn = { role: 'user', text };
    const nextHistory = [...chatHistory, userTurn];
    setChatHistory([...nextHistory, { role: 'ai', text: '…', pending: true }]);
    setChatInput('');
    setChatBusy(true);
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    chatAbortRef.current = controller;

    // Chat-driven execution-plan creation. On a scorecard or trade-off surface,
    // if the user asks for an execution plan (or says "yes" right after Jaspen
    // offered one), build it inline and show a sample card instead of a normal
    // chat reply. Skip on the execution surface — they're already looking at it.
    if (!isExecution) {
      const lastAi = [...chatHistory].reverse().find((m) => m.role === 'ai' && !m.pending);
      if (_detectExecPlanIntent(text, lastAi?.text)) {
        await buildExecutionPlanFromChat(nextHistory, controller?.signal);
        if (chatAbortRef.current === controller) {
          chatAbortRef.current = null;
        }
        return;
      }
    }

    try {
      // Build a thin analysis_context so the agent grounds replies in this
      // artifact. We keep it compact — only the fields the agent needs to
      // reason about this canvas. Manual edits still flow through their own
      // patch endpoints; this chat is for Q&A + AI-assisted edits.
      const ctx = {
        thread_id: threadId,
        artifact_kind: isExecution ? 'execution_plan' : isTradeoff ? 'tradeoff' : 'scorecard',
        scorecard_id: isScorecard ? scorecardId : null,
        scorecard_name: isScorecard ? (snapshot?.name || displayTitle) : displayTitle,
        snapshot: isScorecard ? snapshot : null,
        wbs_summary: isExecution && Array.isArray(wbs?.tasks)
          ? { tasks: wbs.tasks.length }
          : null,
      };

      // Build the view_context the backend actually grounds on. This is the
      // contextual-awareness fix: tell the agent which surface is open and
      // hand it the on-screen ideas (trade-off) or task breakdown (execution).
      const viewContext = {
        surface: 'workspace',
        current_view: isExecution ? 'execution' : isTradeoff ? 'tradeoff' : 'scorecard',
        active_tab: isExecution ? 'execution' : isTradeoff ? 'tradeoff' : 'scorecard',
      };
      if (isScorecard) {
        viewContext.workspace_layout = onePagerMode ? 'one-pager' : 'classic';
        if (onePagerMode) {
          viewContext.presentation_text_slots = [
            'headline', 'summary', 'featured_question', 'takeaway_title', 'next_step_title',
            'next_step_body', 'brand_name', 'company_name', 'report_label', 'tagline',
          ];
          viewContext.presentation_color_slots = ['accent', 'ink', 'tint'];
        }
        viewContext.active_scorecard_id = scorecardId;
        // Pass the active scorecard's NAME + score so the agent knows exactly
        // which idea is on screen. The session only persists one scorecard, so
        // an ID alone isn't resolvable when the user is viewing a synthesized
        // sibling — this stops the "which of the three?" clarifying question.
        const activeName = _pickMeaningful(
          rendered?.project_name, snapshot?.name, snapshot?.project_name,
          snapshot?.title, snapshot?.initiative_name, displayTitle,
        );
        if (activeName) viewContext.active_scorecard_name = activeName;
        const activeScore = Number(rendered?.jaspen_score || snapshot?.jaspen_score || 0);
        if (activeScore) viewContext.active_scorecard_score = activeScore;
        const customBlocks = Array.isArray(overrides?.custom_blocks) ? overrides.custom_blocks : [];
        const visibleCustomBlocks = customBlocks
          .map((block) => ({
            id: String(block?.id || '').trim(),
            heading: String(block?.heading || block?.title || '').trim(),
            body: String(block?.body || block?.text || '').trim(),
          }))
          .filter((block) => block.heading || block.body)
          .slice(0, 12);
        if (visibleCustomBlocks.length) {
          viewContext.custom_blocks = visibleCustomBlocks;
        }

        // Everything else on the canvas. The agent could previously see the
        // scorecard name, the score and any custom blocks, and nothing about
        // the Decision Confidence report or the risk register even though both
        // are on screen. So it answered about surfaces it could not see, and a
        // request about "the risk profile" was carried out by rewriting
        // top_risks, which is a different field on a different section.
        viewContext.visible_sections = sectionLayout
          .filter((section) => !section.collapsed)
          .map((section) => (
            section.key.startsWith(CRITERION_SECTION_PREFIX)
              ? ((rendered?.evidence_profile?.criteria || []).find(
                  (c) => c.key === section.key.slice(CRITERION_SECTION_PREFIX.length),
                )?.label || section.label)
              : section.label
          ))
          .filter(Boolean);

        const profile = rendered?.evidence_profile;
        if (profile) {
          viewContext.decision_confidence = {
            evidence_backed_pct: profile.evidence_backed_pct,
            assumption_dependent_pct: profile.assumption_dependent_pct,
            criteria: (profile.criteria || []).map((c) => ({
              label: c.label,
              grade: c.confidence,
              weight_pct: Math.round((c.weight || 0) * 100),
              swing: c.swing,
              evidence_count: (c.evidence_references || []).length,
              edited: Boolean(c._edited),
            })),
          };
        }

        const risks = Array.isArray(rendered?.top_risks) ? rendered.top_risks : [];
        if (risks.length) {
          viewContext.risk_register = risks.map((r) => ({
            risk: r?.risk,
            probability: r?.probability,
            impact: r?.impact_dollars || r?.impact,
            residual: r?.residual_risk,
            mitigation: r?.mitigation,
            edited: Boolean(r?._edited),
          }));
        }
      }
      if (isTradeoff) {
        // The same list the canvas renders — names + scores — so the agent
        // sees every idea being compared, not just the single stored snapshot.
        viewContext.visible_ideas = (tradeoffIdeas || [])
          .map((s) => ({
            name: _pickMeaningful(
              s?.label, s?.name, s?.project_name, s?.title, s?.initiative_name,
            ) || 'Untitled idea',
            score: Number(s?.jaspen_score || s?.score || 0) || undefined,
          }))
          .filter((s) => s.name);
      }
      if (isExecution && execIdeaId) {
        // Tell the backend which idea's plan is open so the chat agent's WBS
        // mutation tools (add/update/remove task) edit THIS plan, not another —
        // and so the agent grounds on THIS idea (name + score), never baseline.
        viewContext.active_scorecard_id = execIdeaId;
        const ideaName = _pickMeaningful(
          execIdeaSnap?.name, execIdeaSnap?.project_name, execIdeaSnap?.title,
          execIdeaSnap?.label,
        );
        if (ideaName) viewContext.active_scorecard_name = ideaName;
        const ideaScore = Number(execIdeaSnap?.jaspen_score || execIdeaSnap?.score || 0);
        if (ideaScore) viewContext.active_scorecard_score = ideaScore;
      }
      if (isExecution && Array.isArray(wbs?.tasks)) {
        const byStatus = wbs.tasks.reduce((acc, t) => {
          const raw = String(t?.status || 'todo').toLowerCase().replace(/[\s-]+/g, '_');
          const key = raw === 'in_progress' || raw === 'inprogress' ? 'in_progress'
            : raw === 'blocked' ? 'blocked'
            : raw === 'done' || raw === 'complete' || raw === 'completed' ? 'done'
            : 'todo';
          acc[key] = (acc[key] || 0) + 1;
          return acc;
        }, {});
        viewContext.wbs_summary = { total_tasks: wbs.tasks.length, by_status: byStatus };
      }
      viewContext.origin = _workspaceOriginFromBundle(bundle, {
        threadId,
        scorecardName: viewContext.active_scorecard_name || ctx.scorecard_name || displayTitle,
      });

      // Conversation history (Anthropic-friendly role+content shape).
      // Prepend the originating thread conversation so the agent has BOTH the
      // context that led the user into this workspace AND everything they've
      // said here since. Workspace turns live in localStorage (not in
      // bundle.messages), so there's no duplication.
      const originContext = _originContextFromBundle(bundle);
      const workspaceTurns = nextHistory.map((m) => ({
        role: m.role === 'user' ? 'user' : 'assistant',
        content: String(m.text || ''),
      }));
      const history = [...originContext, ...workspaceTurns];

      const resp = await Jaspen.chat({
        message: text,
        conversation_history: history,
        analysis_context: ctx,
        view_context: viewContext,
        analysis_id: threadId,
        abortSignal: controller?.signal,
      });
      const replyText = String(resp?.text || resp?.response || resp?.reply || '').trim()
        || 'Got it — I noted that. (No reply payload was returned.)';
      const finalHistory = [...nextHistory, { role: 'ai', text: replyText }];
      setChatHistory(finalHistory);
      _writeWorkspaceChat(chatKey, finalHistory);

      // If the agent mutated anything, reflect it on EVERY surface without a
      // manual reload. The open card snapshot updates inline below (fast path),
      // but the sidebar idea list + trade-off table read from `bundle`, and the
      // execution canvas reads from `wbs` — so re-fetch those too when a
      // relevant tool ran. This is what kills the "I had to hard-refresh" feel
      // after a chat rename / re-score / task edit.
      const muts = Array.isArray(resp?.mutations) ? resp.mutations : [];
      const anySuccess = muts.some((m) => m && m.success);
      if (anySuccess) {
        // Re-pull the bundle so sidebar/trade-off names + scores refresh
        // (covers rename_thread, generate_scorecard, scenario edits, etc.).
        try {
          const fresh = await Jaspen.fetchBundle(threadId);
          if (fresh) setBundle(fresh);
        } catch (e) {
          console.warn('[workspace] post-edit bundle refetch failed:', e);
        }
        // Execution view: re-pull the open idea's WBS if a task tool ran.
        if (isExecution) {
          const wbsTouched = muts.some(
            (m) => m && m.success && (
              /wbs|execution|task/i.test(String(m.tool || ''))
              // A task date the capture step saved changes the plan too.
              || planChangedByMutation(m)
            )
          );
          if (wbsTouched) {
            try {
              const w = await Jaspen.getThreadWbs(threadId, execIdeaId);
              const pw = w?.project_wbs;
              if (pw && Array.isArray(pw.tasks)) setWbs(pw);
            } catch (e) {
              console.warn('[workspace] post-edit WBS refetch failed:', e);
            }
          }
        }
      }

      // If the agent edited or re-scored the OPEN scorecard in place, reflect
      // it on the canvas without a manual reload. Prefer the updated scorecard
      // the agent returned; otherwise re-fetch the authoritative copy.
      if (isScorecard && scorecardId) {
        const editedHere = muts.some(
          (m) => m && m.success && (
            m.tool === 'patch_scorecard'
            || m.tool === 'update_workspace_presentation'
            || m.tool === 'generate_scorecard'
            || m.tool === 'rename_thread'
          )
        );
        if (editedHere) {
          const acts = Array.isArray(resp?.actions) ? resp.actions : [];
          const updated = acts
            .map((a) => a?.result?.updated_scorecard)
            .find((sc) => sc && String(sc.id || sc.analysis_id || '') === String(scorecardId));
          if (updated && typeof updated === 'object') {
            skipNextSaveRef.current = true;
            setSnapshot(updated);
            // Re-sync local cosmetic overrides from the authoritative card so a
            // stale override (e.g. an old display_overrides.title) can't shadow a
            // chat rename. displayTitle reads ov.title first, so without this the
            // canvas would keep the old name until a hard refresh.
            if (updated.display_overrides && typeof updated.display_overrides === 'object') {
              skipNextSaveRef.current = true;
              setOverrides(updated.display_overrides);
            }
          } else {
            // No inline payload (or it targeted a re-scored id) — re-fetch.
            try {
              const fresh = await Jaspen.getScorecardForWorkspace(threadId, scorecardId);
              const sc = fresh?.scorecard;
              if (sc && typeof sc === 'object') {
                skipNextSaveRef.current = true;
                setSnapshot(sc);
                if (sc.display_overrides && typeof sc.display_overrides === 'object') {
                  skipNextSaveRef.current = true;
                  setOverrides(sc.display_overrides);
                }
              }
            } catch (e) {
              console.warn('[workspace] post-edit scorecard refetch failed:', e);
            }
          }
        }
      }
    } catch (e) {
      if (e?.name === 'AbortError' || controller?.signal?.aborted) {
        const stoppedHistory = [...nextHistory, { role: 'ai', text: 'Stopped.' }];
        setChatHistory(stoppedHistory);
        _writeWorkspaceChat(chatKey, stoppedHistory);
        return;
      }
      console.error('[workspace chat] failed:', e);
      const errorHistory = [
        ...nextHistory,
        { role: 'ai', text: `Jaspen couldn't reply: ${String(e?.message || e || 'unknown error')}. Try again in a moment.` },
      ];
      setChatHistory(errorHistory);
      _writeWorkspaceChat(chatKey, errorHistory);
    } finally {
      if (chatAbortRef.current === controller) {
        chatAbortRef.current = null;
      }
      setChatBusy(false);
    }
  }

  // --- Loading / error states ---
  if (loading) {
    return (
      <div style={{ display:'flex', alignItems:'center', justifyContent:'center', height:'100vh', color:'#475569', fontSize:14 }}>
        Loading workspace…
      </div>
    );
  }
  // For scorecard routes we need a snapshot; tradeoff/execution don't.
  if (error || (isScorecard && !snapshot)) {
    return (
      <div style={{ display:'flex', flexDirection:'column', alignItems:'center', justifyContent:'center', height:'100vh', gap:12, color:'#475569' }}>
        <div style={{ fontSize:15, fontWeight:600, color:'#0f172a' }}>Couldn't open this artifact</div>
        <div style={{ fontSize:13 }}>{error || 'Scorecard not found in this thread.'}</div>
        <Link to="/new" style={{ marginTop:8, padding:'8px 14px', borderRadius:8, background:'#0f172a', color:'#fff', textDecoration:'none', fontSize:13 }}>
          Back to Jaspen
        </Link>
      </div>
    );
  }

  return (
    <div data-ws-root style={{ display:'flex', height:'100vh', background:'#f7f8fa', fontFamily:'Inter Tight, system-ui, sans-serif', position:'relative' }}>
      <style>{`
        /* Custom-block grid: brand-tinted drag placeholder + always-visible SE resize handle */
        .jw-block-grid .react-grid-placeholder { background: rgba(160, 3, 108, 0.12) !important; border-radius: 10px; }
        .jw-block-grid .react-resizable-handle { opacity: 0.55; }
        .jw-block-grid .react-grid-item:hover .react-resizable-handle { opacity: 1; }
        @media print {
          @page { margin: 12mm; }
          * { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }
          [data-ws-sidebar] { display: none !important; }
          [data-ws-topbar] { display: none !important; }
          /* [data-ws-root] -> [data-ws-main] -> [data-ws-canvas] is a flex chain,
             each level using flex:1 into the one above. Flipping the root's
             height from 100vh to auto (below) leaves nothing definite for that
             chain to grow into, so every flex:1 descendant collapses toward
             ZERO height -- overflow:visible then has nothing to show, since it
             only stops clipping, it doesn't add height. Print pagination reads
             box height, not paint, so a collapsed chain prints as a blank page.
             Breaking display:flex at every level turns the whole thing into
             ordinary block flow, which paginates on real content height. */
          [data-ws-root] { display: block !important; height: auto !important; }
          [data-ws-main] { display: block !important; width: 100% !important; height: auto !important; flex: none !important; overflow: visible !important; }
          [data-ws-canvas] { display: block !important; height: auto !important; flex: none !important; overflow: visible !important; padding: 0 !important; }
          /* Editing affordances are screen-only — they'd print as stray dots and
             handles over the user's layout. */
          [data-workspace-export-hide],
          [data-scorecard-export-hide],
          .blk-drag-handle,
          .react-resizable-handle { display: none !important; }
          /* Cards use inner scroll bodies on screen. Paper doesn't scroll, so
             show the text rather than clipping it — this is exactly the content
             the screenshot exporter used to drop. Heights are left alone: an
             under-sized card spills visibly instead of losing text silently. */
          [data-ws-canvas] [style*="overflow"] { overflow: visible !important; }
          /* Keep a card whole on one sheet where the browser can manage it. */
          .jw-block-grid .react-grid-item { break-inside: avoid; page-break-inside: avoid; }
        }
      `}</style>

      {/* === "Plan already exists" choice modal === */}
      {executionPlanDecisionDialog}
      {planExistsPrompt && (
        <div
          role="presentation"
          onClick={() => setPlanExistsPrompt(null)}
          style={{
            position:'fixed', inset:0, zIndex:9999, background:'rgba(15,23,42,0.45)',
            display:'flex', alignItems:'center', justifyContent:'center', padding:16,
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            onClick={(e) => e.stopPropagation()}
            style={{
              width:'min(440px, 100%)', background:'#fff', borderRadius:14,
              boxShadow:'0 20px 60px rgba(15,23,42,0.3)', padding:'22px 22px 18px',
              fontFamily:'Inter Tight, system-ui, sans-serif',
            }}
          >
            <div style={{ fontSize:16, fontWeight:700, color:'#0f172a', marginBottom:8 }}>
              Execution plan already exists
            </div>
            <div style={{ fontSize:13.5, color:'#475569', lineHeight:1.55, marginBottom:18 }}>
              {planExistsPrompt.scorecardName ? <><strong>{planExistsPrompt.scorecardName}</strong> already has an execution plan</> : 'This idea already has an execution plan'}
              {planExistsPrompt.taskCount ? ` (${planExistsPrompt.taskCount} task${planExistsPrompt.taskCount === 1 ? '' : 's'})` : ''}.
              {' '}Open the current plan, or generate a new one to replace it?
            </div>
            <div style={{ display:'flex', gap:10, justifyContent:'flex-end', flexWrap:'wrap' }}>
              <button
                type="button"
                onClick={() => {
                  const fn = planExistsPrompt.onGenerateNew;
                  setPlanExistsPrompt(null);
                  if (typeof fn === 'function') fn();
                }}
                style={{
                  padding:'9px 14px', borderRadius:9, border:'1px solid #cbd5e1',
                  background:'#fff', color:'#0f172a', fontSize:13, fontWeight:600, cursor:'pointer',
                }}
              >
                Generate new plan
              </button>
              <button
                type="button"
                onClick={() => {
                  const sid = planExistsPrompt.scorecardId;
                  setPlanExistsPrompt(null);
                  openExistingPlan(sid);
                }}
                style={{
                  padding:'9px 16px', borderRadius:9, border:'1px solid #a0036c',
                  background:'#a0036c', color:'#fff', fontSize:13, fontWeight:600, cursor:'pointer',
                }}
              >
                Open current plan
              </button>
            </div>
          </div>
        </div>
      )}

      {/* === LEFT SIDEBAR: scoped chat === */}
      <aside
        data-ws-sidebar
        style={{
          width: sidebarOpen ? 340 : 0,
          flexShrink: 0,
          background: '#fff',
          borderRight: sidebarOpen ? '1px solid #e6eaf2' : 'none',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          transition: 'width 0.25s ease',
          position: 'relative',
        }}
      >
        <div style={{ padding:'14px 16px', borderBottom:'1px solid #e6eaf2' }}>
          <div style={{ fontSize:12, color:'#64748b', textTransform:'uppercase', letterSpacing:'0.06em', fontWeight:600 }}>
            Workspace
          </div>
          <div style={{ fontSize:14, color:'#0f172a', marginTop:4, fontWeight:600 }}>
            {displayTitle}
          </div>
          <div style={{ fontSize:12, color:'#64748b', marginTop:2 }}>
            {isExecution
              ? <>Editing execution plan. <span style={{ color:'#0f172a', fontWeight:500 }}>Manual edits are free</span>; AI edits cost credits.</>
              : isTradeoff
                ? <>Viewing trade-off comparison. <span style={{ color:'#0f172a', fontWeight:500 }}>Ask Jaspen anything</span> about the comparison.</>
                : <>Editing cosmetic fields. <span style={{ color:'#0f172a', fontWeight:500 }}>Manual edits are free</span>; AI edits cost credits.</>}
          </div>
        </div>

        {/* Chat thread */}
        <div ref={chatScrollRef} style={{ flex:1, overflow:'auto', padding:'12px 16px', display:'flex', flexDirection:'column', gap:10 }}>
          {chatHistory.length === 0 && (
            <div style={{ fontSize:12, color:'#94a3b8', lineHeight:1.5 }}>
              {isExecution
                ? 'Ask Jaspen to reassign tasks, shift dates, or regenerate the plan — or click any cell on the canvas to edit directly.'
                : 'Ask Jaspen to rewrite copy, adjust tone, or tweak styling — or click anything on the canvas to edit directly.'}
            </div>
          )}
          {chatHistory.map((m, i) => {
            const isAi = m.role !== 'user';
            const parsed = isAi && !m.pending ? parseChoicePrompt(m.text) : { text: m.text, choice: null };
            return (
            <React.Fragment key={i}>
            <div
              style={{
                alignSelf: m.role === 'user' ? 'flex-end' : 'flex-start',
                maxWidth:'90%', padding:'8px 12px', borderRadius:10,
                background: m.role === 'user' ? '#0f172a' : '#f1f5f9',
                color: m.role === 'user' ? '#fff' : '#0f172a',
                fontSize:13, lineHeight:1.5,
                ...(m.role === 'user' ? userMessageWhitespaceStyle : {}),
              }}
            >
              {m.role === 'user' ? (
                m.text
              ) : (
                <ReactMarkdown
                  remarkPlugins={[remarkGfm]}
                  components={{
                    p: ({ children }) => <p style={{ margin:'0 0 6px', lineHeight:1.5 }}>{children}</p>,
                    h1: ({ children }) => <p style={{ margin:'6px 0 4px', fontWeight:700, fontSize:14 }}>{children}</p>,
                    h2: ({ children }) => <p style={{ margin:'6px 0 4px', fontWeight:700, fontSize:13 }}>{children}</p>,
                    h3: ({ children }) => <p style={{ margin:'6px 0 4px', fontWeight:600, fontSize:13 }}>{children}</p>,
                    ul: ({ children }) => <ul style={{ margin:'4px 0', paddingLeft:16 }}>{children}</ul>,
                    ol: ({ children }) => <ol style={{ margin:'4px 0', paddingLeft:16 }}>{children}</ol>,
                    li: ({ children }) => <li style={{ marginBottom:2, lineHeight:1.45 }}>{children}</li>,
                    strong: ({ children }) => <strong style={{ fontWeight:600 }}>{children}</strong>,
                    table: ({ children }) => <table style={{ borderCollapse:'collapse', fontSize:12, margin:'6px 0', width:'100%' }}>{children}</table>,
                    th: ({ children }) => <th style={{ border:'1px solid #cbd5e1', padding:'3px 6px', background:'#e2e8f0', textAlign:'left' }}>{children}</th>,
                    td: ({ children }) => <td style={{ border:'1px solid #cbd5e1', padding:'3px 6px' }}>{children}</td>,
                    code: ({ children }) => <code style={{ background:'#e2e8f0', borderRadius:3, padding:'1px 4px', fontSize:12 }}>{children}</code>,
                  }}
                >
                  {m.pending ? '…' : String(parsed.text || '')}
                </ReactMarkdown>
              )}
              {m.execPlan && (
                <div style={{ marginTop:8, background:'#fff', border:'1px solid #e6eaf2', borderRadius:10, overflow:'hidden' }}>
                  <div style={{ padding:'8px 10px', borderBottom:'1px solid #eef1f6', display:'flex', alignItems:'center', gap:6 }}>
                    <FontAwesomeIcon icon={faDiagramProject} style={{ color:'#a0036c', fontSize:12 }} />
                    <span style={{ fontSize:11.5, fontWeight:600, color:'#0f172a' }}>
                      Execution plan · {m.execPlan.total} task{m.execPlan.total === 1 ? '' : 's'}
                    </span>
                  </div>
                  <div style={{ padding:'6px 10px' }}>
                    {(m.execPlan.tasks || []).map((t, ti) => (
                      <div key={ti} style={{ display:'flex', gap:6, alignItems:'baseline', padding:'3px 0', fontSize:11.5, color:'#334155' }}>
                        <span style={{ color:'#a0036c', fontFamily:'JetBrains Mono,monospace', fontSize:10 }}>{String(ti + 1).padStart(2, '0')}</span>
                        <span style={{ flex:1, lineHeight:1.4 }}>{String(t?.title || t?.name || t?.task || 'Untitled task')}</span>
                      </div>
                    ))}
                    {m.execPlan.total > (m.execPlan.tasks || []).length && (
                      <div style={{ fontSize:10.5, color:'#94a3b8', paddingTop:2 }}>
                        +{m.execPlan.total - (m.execPlan.tasks || []).length} more…
                      </div>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => navigate(
                      `/workspace/${threadId}/${SENTINEL_EXECUTION}` +
                      (m.execPlan.scorecardId ? `?idea=${encodeURIComponent(m.execPlan.scorecardId)}` : '')
                    )}
                    style={{
                      width:'100%', padding:'8px 10px', border:'none', borderTop:'1px solid #eef1f6',
                      background:'#0f172a', color:'#fff', cursor:'pointer', fontSize:12, fontWeight:600,
                      display:'flex', alignItems:'center', justifyContent:'center', gap:6,
                    }}
                  >
                    <FontAwesomeIcon icon={faDiagramProject} style={{ fontSize:11 }} />
                    Open in workspace
                  </button>
                </div>
              )}
            </div>
            {parsed.choice && (
              <div style={{ alignSelf:'flex-start', maxWidth:'94%' }}>
                <ChoicePrompt
                  choice={parsed.choice}
                  accent={ringColor}
                  disabled={m !== latestChoiceTurn || chatBusy}
                  onChoose={(v) => sendChat(v)}
                />
              </div>
            )}
            </React.Fragment>
            );
          })}
        </div>

        {/* Chat input */}
        <div style={{ padding:'10px 12px 14px', borderTop:'1px solid #e6eaf2' }}>
          <div style={{ display:'flex', alignItems:'flex-end', gap:6, background:'#f7f8fa', borderRadius:10, padding:'8px 10px' }}>
            <textarea
              ref={chatComposerRef}
              rows={1}
              value={chatInput}
              onChange={(e) => setChatInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat(); } }}
              placeholder={chatBusy ? 'Jaspen is replying…' : 'Describe a change…'}
              disabled={chatBusy}
              style={{ flex:1, border:'none', outline:'none', background:'transparent', fontSize:13, color:'#0f172a', resize:'none', maxHeight:140, overflowY:'auto', lineHeight:1.45, fontFamily:'inherit', padding:0 }}
            />
            {chatBusy ? (
              <button
                type="button"
                onClick={stopWorkspaceChat}
                style={{
                  width:30, height:30, borderRadius:8, border:'none',
                  background:'#a0036c', color:'#fff', cursor:'pointer',
                  display:'flex', alignItems:'center', justifyContent:'center',
                }}
                aria-label="Stop the in-flight reply"
                title="Stop"
              >
                <span style={{ width:12, height:12, background:'#fff', borderRadius:2, display:'inline-block' }} />
              </button>
            ) : (
              <button
                onClick={sendChat}
                disabled={!chatInput.trim()}
                style={{
                  width:30, height:30, borderRadius:8, border:'none',
                  background: chatInput.trim() ? '#0f172a' : '#cbd5e1',
                  color:'#fff', cursor: chatInput.trim() ? 'pointer' : 'not-allowed',
                  display:'flex', alignItems:'center', justifyContent:'center',
                }}
                aria-label="Send"
              >
                <FontAwesomeIcon icon={faPaperPlane} style={{ fontSize:11 }} />
              </button>
            )}
          </div>
        </div>
      </aside>

      {/* Sidebar toggle tab */}
      <button
        data-ws-sidebar
        onClick={() => setSidebarOpen((o) => !o)}
        title={sidebarOpen ? 'Collapse chat' : 'Expand chat'}
        style={{
          position: 'absolute',
          left: sidebarOpen ? 332 : 0,
          top: '50%',
          transform: 'translateY(-50%)',
          zIndex: 10,
          width: 20,
          height: 48,
          borderRadius: sidebarOpen ? '0 6px 6px 0' : '0 6px 6px 0',
          border: '1px solid #a0036c',
          borderLeft: sidebarOpen ? 'none' : '1px solid #a0036c',
          background: '#a0036c',
          color: '#fff',
          cursor: 'pointer',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: 10,
          transition: 'left 0.25s ease',
          padding: 0,
          boxShadow: sidebarOpen ? 'none' : '0 8px 18px rgba(160, 3, 108, 0.22)',
        }}
        aria-label={sidebarOpen ? 'Collapse chat panel' : 'Expand chat panel'}
      >
        {sidebarOpen ? '‹' : '›'}
      </button>

      {/* === CENTER: canvas === */}
      <main data-ws-main style={{ flex:1, display:'flex', flexDirection:'column', overflow:'hidden' }}>
        <div data-ws-topbar style={{ padding: onePagerMode ? '14px 28px 12px' : '18px 28px', borderBottom:'1px solid #e6eaf2', background:'#fff', display:'flex', alignItems:'center', justifyContent:'space-between', flexWrap: onePagerMode ? 'wrap' : undefined, rowGap: onePagerMode ? 10 : undefined }}>
          <div style={{ display:'flex', alignItems:'baseline', gap:10 }}>
            {isScorecard ? (
              // The top-bar title is the most prominent one — make it inline-
              // editable too (not just the in-card title) so a manual rename
              // works from where the user actually looks. Commits to the same
              // cosmetic override the in-card title uses. Trade-off/execution
              // titles are derived (or edited in their own canvas), so they stay
              // static here.
              <EditableText
                value={displayTitle}
                onCommit={(v) => setOverride('title', v)}
                style={{ margin:0, fontSize:18, fontWeight:600, color:'#0f172a' }}
              />
            ) : (
              <h1 style={{ margin:0, fontSize:18, fontWeight:600, color:'#0f172a' }}>{displayTitle}</h1>
            )}
            {!onePagerMode && saving && (
              <span style={{ fontSize:11, color:'#94a3b8' }}>Saving…</span>
            )}
            {!onePagerMode && !saving && saveError && (
              <span style={{ fontSize:11, color:'#dc2626' }} title={saveError}>Save failed</span>
            )}
            {!onePagerMode && !saving && !saveError && exportError && (
              <span style={{ fontSize:11, color:'#dc2626' }} title={exportError}>{exportError}</span>
            )}
            {!onePagerMode && !saving && !saveError && !exportError && Object.keys(overrides).length > 0 && (
              <span style={{ fontSize:11, color:'#94a3b8' }}>Saved</span>
            )}
          </div>
          {onePagerMode && (
            // Two lines: title and Back to Jaspen on top, actions below, so
            // longer scorecard names never crowd the buttons.
            <Link
              to={`/new?sid=${encodeURIComponent(threadId)}`}
              title="Back to Jaspen"
              style={{ display:'inline-flex', alignItems:'center', gap:6, color:'#475569', textDecoration:'none', fontSize:13, whiteSpace:'nowrap' }}
            >
              <FontAwesomeIcon icon={faArrowLeft} />
              Back to Jaspen
            </Link>
          )}
          {onePagerMode ? (
          <div className="op-shell op-topbar op-topbar--row" aria-label="Scorecard actions">
            <button type="button" className="op-btn" onClick={() => setReportEditing(true)} disabled={reportEditing}>Edit</button>
            <EmailResultsButton
              ref={emailResultsRef}
              hideTrigger
              threadId={threadId}
              scorecardId={scorecardId}
              outputTypes={['scorecard_detail']}
            />
            <button type="button" className="op-btn" onClick={() => emailResultsRef.current?.open()}>Email</button>
            <ShareButton
              threadId={threadId}
              artifactType="scorecard"
              scorecardId={scorecardId}
              className="op-btn op-btn--primary"
              label="Share link"
            />
            <button type="button" className="op-btn" onClick={() => downloadExport('pptx', 'pptx', 'PowerPoint')} disabled={Boolean(scorecardExporting)}>
              {scorecardExporting ? 'Working…' : 'PowerPoint'}
            </button>
            <button
              type="button"
              className="op-btn op-btn--accent"
              onClick={() => buildExecutionPlan({ source: 'scorecard', scorecard_id: scorecardId })}
              disabled={Boolean(buildingPlan)}
              title="Generate an execution plan from this scorecard"
            >
              {buildingPlan ? 'Building plan…' : 'Build Execution Plan'}
            </button>
            <button type="button" className="op-btn op-btn--quiet" onClick={flushSave} disabled={saving} title="Save now">
              {saving ? 'Saving…' : savedFlash ? 'Saved ✓' : 'Save'}
            </button>
            <button
              type="button"
              className="op-btn op-btn--quiet"
              onClick={resetOverrides}
              disabled={Object.keys(overrides).length === 0}
              title={Object.keys(overrides).length === 0 ? 'No manual edits to reset' : 'Reset manual edits to the original'}
            >
              Reset
            </button>
          </div>
          ) : (
          <div style={{ display:'flex', gap:8 }}>
            {/* Force-save: explicit reassurance even though edits auto-save. */}
            {isScorecard && (
              <button
                type="button"
                onClick={flushSave}
                disabled={saving}
                title="Save now"
                style={{
                  padding:'8px 12px', borderRadius:8, border:'1px solid #d6dce6',
                  background: savedFlash ? '#ecfdf3' : '#fff',
                  color: savedFlash ? '#0d7a3e' : '#0f172a',
                  cursor: saving ? 'wait' : 'pointer', fontSize:13, fontWeight:500,
                }}
              >
                {saving ? 'Saving…' : savedFlash ? 'Saved ✓' : 'Save'}
              </button>
            )}
            {/* Reset only applies to scorecard cosmetic overrides. The
                execution plan has its own Undo/Redo inside the canvas, and
                the trade-off surface has nothing to reset — so we hide the
                button there (it was permanently disabled = "doesn't work"). */}
            {isScorecard && (
              <button
                type="button"
                onClick={resetOverrides}
                disabled={Object.keys(overrides).length === 0}
                title={Object.keys(overrides).length === 0 ? 'No manual edits to reset' : 'Reset manual edits to the original'}
                style={{
                  padding:'8px 12px', borderRadius:8, border:'1px solid #d6dce6',
                  background:'#fff', color:'#0f172a', cursor: Object.keys(overrides).length === 0 ? 'not-allowed' : 'pointer',
                  fontSize:13, opacity: Object.keys(overrides).length === 0 ? 0.5 : 1,
                }}
              >
                <FontAwesomeIcon icon={faRotateLeft} style={{ marginRight:6 }} />
                Reset
              </button>
            )}
            {isScorecard && (
              // #4 custom colors: set the scorecard's brand accent. Writes
              // display_overrides.accent_color -> rendered._accent_color -> ringColor,
              // which the score ring, category label, recommendation, and primary
              // action all use. Carried into PDF/Word exports server-side.
              <input
                type="color"
                value={/^#[0-9a-fA-F]{6}$/.test(ringColor) ? ringColor : '#a0036c'}
                onChange={(e) => setOverride('accent_color', e.target.value)}
                title="Scorecard accent color"
                aria-label="Scorecard accent color"
                style={{ width:30, height:30, padding:2, border:'1px solid #e6eaf2', borderRadius:8, background:'#fff', cursor:'pointer' }}
              />
            )}
            {isScorecard && (
              <button
                type="button"
                onClick={() => buildExecutionPlan({ source: 'scorecard', scorecard_id: scorecardId })}
                disabled={Boolean(buildingPlan)}
                title="Generate an execution plan from this scorecard"
                style={{
                  padding:'8px 12px', borderRadius:8,
                  border: `1px solid ${ringColor}`,
                  background:'#fff', color: ringColor,
                  cursor: buildingPlan ? 'wait' : 'pointer', fontSize:13, fontWeight:600,
                  opacity: buildingPlan ? 0.7 : 1,
                }}
              >
                <FontAwesomeIcon
                  icon={buildingPlan ? faSpinner : faDiagramProject}
                  spin={Boolean(buildingPlan)}
                  style={{ marginRight:6 }}
                />
                {buildingPlan ? 'Building plan…' : 'Build Execution Plan'}
              </button>
            )}
            {(isScorecard || isTradeoff || isExecution) && (
              <EmailResultsButton
                ref={emailResultsRef}
                hideTrigger
                threadId={threadId}
                scorecardId={isScorecard
                  ? scorecardId
                  : isExecution
                    ? (execIdeaId || resolvedExecScorecardId || null)
                    : null}
                outputTypes={isTradeoff
                  ? ['ranked_ideas', 'tradeoff', 'why_this_order', 'evidence_gaps_assumptions_risks', 'what_could_change_order']
                  : isExecution
                    ? ['ranked_ideas', 'scorecards', 'why_this_order', 'evidence_gaps_assumptions_risks', 'what_could_change_order', 'starter_execution_plan']
                    : ['scorecard_detail']}
              />
            )}
            {(isScorecard || isTradeoff) && (
              // Share is the primary way to send a scorecard or trade-off out:
              // Copy link, Download PDF, and Email all use the same frozen copy.
              <ShareButton
                threadId={threadId}
                artifactType={isTradeoff ? 'tradeoff' : 'scorecard'}
                scorecardId={isScorecard ? scorecardId : null}
                className="share-btn share-btn--primary"
              />
            )}
            {isExecution && (
              <PmSyncPanel
                threadId={threadId}
                planKey={execIdeaId || resolvedExecScorecardId || wbs?.scorecard_id || ''}
                taskCount={Array.isArray(wbs?.tasks) ? wbs.tasks.length : 0}
                onPlanUpdated={async () => {
                  const response = await Jaspen.getThreadWbs(
                    threadId,
                    execIdeaId || resolvedExecScorecardId || wbs?.scorecard_id || null,
                  );
                  const next = response?.project_wbs;
                  if (next && Array.isArray(next.tasks)) setWbs(next);
                  return next || null;
                }}
              />
            )}
            {(isScorecard || isTradeoff || isExecution) && (() => {
              // One "Export" menu everywhere: Email (opens the same dialog the
              // old standalone "Email this to me" button used, and now also
              // attaches the PowerPoint) plus whichever file download is
              // actually reliable for this view. The client print/PDF path
              // for scorecards still doesn't reliably save, even after fixing
              // the ScoreDashboard.css conflict, so PowerPoint is the
              // supported scorecard download for now instead.
              const exporting = isExecution ? executionExporting : Boolean(scorecardExporting);
              const items = isExecution
                ? [
                  { label: 'Excel', act: () => { void downloadExecutionExport(); } },
                  { label: 'Email', act: () => { emailResultsRef.current?.open(); } },
                ]
                : isTradeoff
                  ? [
                    // PDF now comes from Share, which prints the shared-page design.
                    { label: 'Email', act: () => { emailResultsRef.current?.open(); } },
                  ]
                  : [
                    { label: 'Email', act: () => { emailResultsRef.current?.open(); } },
                    { label: 'PowerPoint', act: () => downloadExport('pptx', 'pptx', 'PowerPoint') },
                  ];
              return (
                <div style={{ position:'relative' }}>
                  <button
                    type="button"
                    onClick={() => setExportMenuOpen((o) => !o)}
                    disabled={exporting}
                    style={{ padding:'8px 14px', borderRadius:8, border:'none', background:'#0f172a', color:'#fff', cursor: exporting ? 'wait' : 'pointer', fontSize:13, fontWeight:500, display:'flex', alignItems:'center', gap:6, opacity: exporting ? 0.72 : 1 }}
                  >
                    <FontAwesomeIcon icon={exporting ? faSpinner : faDownload} spin={exporting} />
                    {exporting ? 'Working…' : 'Export'}
                    <span style={{ fontSize:10, opacity:0.8 }}>▾</span>
                  </button>
                  {exportMenuOpen && (
                    <>
                      <div onClick={() => setExportMenuOpen(false)} style={{ position:'fixed', inset:0, zIndex:40 }} />
                      <div style={{ position:'absolute', top:'calc(100% + 6px)', right:0, zIndex:41, background:'#fff', border:'1px solid #e6eaf2', borderRadius:10, boxShadow:'0 8px 24px rgba(22,31,59,0.12)', minWidth:170, padding:6, display:'flex', flexDirection:'column' }}>
                        {items.map((it, i) => (
                          <button
                            key={i}
                            type="button"
                            onClick={() => { it.act(); setExportMenuOpen(false); }}
                            style={{ textAlign:'left', padding:'8px 10px', border:'none', background:'transparent', color:'#0f172a', cursor:'pointer', fontSize:13, borderRadius:6, display:'flex', justifyContent:'space-between', alignItems:'center', gap:10 }}
                            onMouseEnter={(e) => { e.currentTarget.style.background = '#f5f7fa'; }}
                            onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}
                          >
                            <span>{it.label}</span>
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              );
            })()}
            {/* Single, always-visible Back to Jaspen link, right of the export action —
                replaces the sidebar + collapsed variants so there's one consistent
                control across surfaces. Preserves the thread via ?sid. */}
            <Link
              to={`/new?sid=${encodeURIComponent(threadId)}`}
              title="Back to Jaspen"
              style={{ display:'inline-flex', alignItems:'center', gap:6, color:'#475569', textDecoration:'none', fontSize:13, paddingLeft:4, whiteSpace:'nowrap' }}
            >
              <FontAwesomeIcon icon={faArrowLeft} />
              Back to Jaspen
            </Link>
          </div>
          )}
        </div>

        {isExecution && !loading && bundle?.thread?.id === threadId && execIdeaSnap
            && planBelongsToOption(wbs, execIdeaSnap) && (
              <RecordDecisionPanel
                key={threadId + ':' + resolvePlanOptionId(wbs)}
                threadId={threadId}
                alternatives={[execIdeaSnap.project_name || execIdeaSnap.name || 'this option']}
                selectedAlternative={execIdeaSnap.project_name || execIdeaSnap.name || 'this option'}
                decisionKit={execIdeaSnap.decision_kit || null}
                scorecard={execIdeaSnap}
              />
        )}
        {(isScorecard || isTradeoff) && failedPlanRequest && (
          <ExecutionPlanBuildFailure
            message={executionPlanFailure}
            busy={Boolean(buildingPlan)}
            onRetry={() => buildExecutionPlan(failedPlanRequest)}
            style={{ borderRadius: 0, border: 'none', borderBottom: '1px solid #f3d0d0', padding: '8px 28px' }}
          />
        )}

        {onePagerMode && (saveError || exportError) && (
          <div role="alert" style={{ padding:'6px 28px', background:'#fff5f5', borderBottom:'1px solid #f3d0d0', color:'#b42318', fontSize:12 }}>
            {saveError ? `Save failed: ${saveError}` : exportError}
          </div>
        )}

        {/* Canvas */}
        <div data-ws-canvas style={{ flex:1, overflow:'auto', background: isTradeoff ? undefined : '#eceff5', padding: isTradeoff ? 0 : '32px 48px' }}>
          {isTradeoff ? (
            // Trade-off canvas: full TradeoffView render. Cosmetic edits
            // (title overrides etc.) will land in v1.1 — this v1 shows the
            // full comparison surface inside the Workspace shell so the user
            // can already 'view large' and download.
            //
            // We merge baseline + current into the snapshots list because for
            // older threads `bundle.scorecard_snapshots` may be empty even
            // when a baseline exists — TradeoffView's empty state would then
            // hide a comparison that actually has data to show.
            <div ref={tradeoffExportRef} data-tradeoff-export style={{ display:'flex', flexDirection:'column' }}>
              {(() => {
                // Use the shared `tradeoffIdeas` memo so the canvas and the
                // sidebar chat's view_context render the exact same set of
                // ideas (snapshots + baseline + current + scenarios, de-duped).
                const list = tradeoffIdeas;

                // Diagnostic visibility — log every source the Trade-off view
                // pulled from so the user (and we) can see exactly where the
                // data came from / why it might be empty.
                if (typeof console !== 'undefined' && console.log) {
                  console.log('[Trade-off Workspace]', {
                    threadId,
                    bundleLoaded: Boolean(bundle),
                    bundleError,
                    snapshotsFromBundle: (bundle?.scorecard_snapshots || []).length,
                    hasBaseline: Boolean(bundle?.baseline_scorecard),
                    hasCurrent: Boolean(bundle?.current_scorecard),
                    scenariosFromBundle: (bundle?.scenarios || []).length,
                    listLength: list.length,
                  });
                }

                // Honest error path: when bundle didn't load at all, say so
                // instead of falling through to "Score an idea" — that
                // empty-state was misleading users into thinking they had
                // no scorecards when the real cause was a fetch failure.
                if (!bundle && bundleError) {
                  return (
                    <div style={{ flex:1, display:'flex', alignItems:'center', justifyContent:'center', padding:40, flexDirection:'column', gap:10 }}>
                      <div style={{ fontSize:14, fontWeight:600, color:'#0f172a' }}>Couldn't load trade-off data</div>
                      <div style={{ fontSize:12.5, color:'#5a6585', maxWidth:480, textAlign:'center' }}>
                        {bundleError}
                      </div>
                      <button
                        type="button"
                        onClick={() => window.location.reload()}
                        style={{ marginTop:8, padding:'8px 14px', borderRadius:8, background:'#0f172a', color:'#fff', border:'none', fontSize:13, cursor:'pointer' }}
                      >Refresh</button>
                    </div>
                  );
                }

                return (
                  <TradeoffView
                    flow
                    scorecardSnapshots={list}
                    strategyObjective={bundle?.strategy_objective || 'balanced'}
                    portfolioAnalysis={null}
                    onAsk={() => { /* no-op for now */ }}
                    asking={false}
                    threadId={threadId}
                    buildingPlanId={buildingPlan}
                    onBuildExecutionPlan={(idea) => buildExecutionPlan({
                      source: idea?.snapId || idea?.id,
                      scorecard_id: idea?.snapId || undefined,
                      scenario_id: idea?._snap?.scenario_id || idea?._snap?.scenarioId || undefined,
                    })}
                    onOpenIdeaWorkspace={(idea) => {
                      const ideaId = idea?.snapId || idea?.id;
                      if (ideaId) navigate(`/workspace/${threadId}/${ideaId}`);
                    }}
                  />
                );
              })()}
            </div>
          ) : isExecution ? (
            <JaspenExecutionCanvas
              threadId={threadId}
              scorecardId={execIdeaId}
              bundle={bundle}
              wbs={wbs}
              displayTitle={(() => {
                // The header names the IDEA whose plan is open (?idea=) and
                // NOTHING else — each idea stands on its own. No baseline /
                // scenario fallback: that's exactly the cross-idea leakage we're
                // killing. If we can't resolve the idea, stay generic.
                if (execIdeaSnap) {
                  const fromIdea = _pickMeaningful(
                    execIdeaSnap?.display_overrides?.title,
                    execIdeaSnap?.name, execIdeaSnap?.project_name,
                    execIdeaSnap?.title, execIdeaSnap?.label,
                  );
                  if (fromIdea) return fromIdea;
                }
                // Fall back to the plan's own name, then a neutral label —
                // never another idea's identity.
                return _pickMeaningful(wbs?.name) && wbs?.name !== 'AI Generated Project Plan'
                  ? wbs.name
                  : 'Execution plan';
              })()}
              score={Number(execIdeaSnap?.jaspen_score || execIdeaSnap?.score || 0) || null}
              isWinner={!!execIdeaSnap && String(execIdeaSnap?.id || execIdeaSnap?.analysis_id || '') === String(bundle?.selected_scorecard_id || bundle?.adopted_scenario_id || '')}
              onAskJaspen={(text) => {
                setChatInput(text);
              }}
              showPlanActions={false}
              loading={loading}
            />
          ) : (
          classicCanvas ? (
          <div
            ref={scorecardExportRef}
            data-scorecard-export
            // Reads as the page rather than a card floating on it. The rounded
            // corners, drop shadow and 980px cap made every section look like a
            // card inside a card. The white background stays: this node is the
            // export root, and a transparent one renders unpredictably in the
            // PDF and PowerPoint capture.
            style={{
              // Deep enough that white cards read as sitting ON it. At a
              // lighter value the cards and the page were the same surface
              // and the two-layer structure disappeared.
              maxWidth:1240, margin:'0 auto', background:'#eceff5',
              padding:'20px 16px 40px',
            }}
          >
            {/* Title — editable */}
            <EditableText
              value={displayTitle}
              onCommit={(v) => setOverride('title', v)}
              style={{ fontSize:24, fontWeight:600, color:'#0f172a', letterSpacing:'-0.01em' }}
            />

            {/* Built-in sections on the SAME kind of grid as custom blocks: drag the
                ⠿ handle to move, drag the SE corner to resize to any size (no more 4
                fixed widths). */}
            {(() => {
              const _visibleSections = sectionLayout.filter((s) => {
                if (s.key === 'executive') return !!rendered?.executive_summary || rendered?._display_overrides?.executive_summary !== undefined;
                if (s.key === 'risks') return (Array.isArray(rendered?.top_risks) && rendered.top_risks.length > 0) || rendered?._display_overrides?.top_risks !== undefined;
                if (s.key === 'scenario') return !!recommendedScenario || rendered?._display_overrides?.recommended_scenario !== undefined;
                return true;
              });
              // ── Custom blocks live on the SAME grid as built-in sections so a new
              //    block (e.g. a risk-mitigation list) can sit right next to a built-in
              //    card (e.g. Top Risks). One BlockGrid; onLayoutChange is split by key
              //    below — section keys -> sectionLayout, blk_ ids -> custom_blocks.
              const blocks = Array.isArray(overrides?.custom_blocks) ? overrides.custom_blocks : [];
              const updateBlocks = (next) => setOverride('custom_blocks', next.length ? next : null);
              const accent = ringColor;
              // A small, strategic set of element types — not boiling the ocean.
              const BLOCK_TYPES = [
                { key: 'text', label: 'Text section', hint: 'Heading + paragraph', defaultHeading: 'New section' },
                { key: 'callout', label: 'Callout', hint: 'Highlighted note box', defaultHeading: 'Note' },
                { key: 'quote', label: 'Quote', hint: 'Italic, attributed', defaultHeading: 'Quote' },
              ];
              const addBlock = (type) => {
                const def = BLOCK_TYPES.find((t) => t.key === type) || BLOCK_TYPES[0];
                // Place the new tile in a fresh row below everything else on the grid.
                const sectionMaxY = _visibleSections.reduce((m, s) => Math.max(m, (Number.isFinite(s?.y) ? s.y : 0) + (Number.isFinite(s?.h) ? s.h : 5)), 0);
                const blockMaxY = blocks.reduce((m, b) => Math.max(m, (Number.isFinite(b?.y) ? b.y : 0) + (Number.isFinite(b?.h) ? b.h : 4)), 0);
                const maxY = Math.max(sectionMaxY, blockMaxY);
                updateBlocks([...blocks, { id: `blk_${Date.now()}`, type: def.key, heading: def.defaultHeading, body: '', x: 0, y: maxY, w: 6, h: 4 }]);
              };

              // Built-in section layout items (keyed by section.key).
              const _sectionLayoutItems = _visibleSections.map((s, i) => {
                // Decision Confidence is sized from what it renders, supplied
                // here rather than written into state. State loses: the grid
                // reports its own layout on every change and that write-back
                // overwrote the computed height every time, so the section
                // silently kept a size that fit nothing. A size the user drags
                // is recorded and wins over the computation.
                let computed = null;
                if (!s.hUser) {
                  if (s.key === 'confidence') computed = confidenceRows;
                  else if (s.key === 'risks') computed = riskRows;
                  else if (s.key === 'impact') computed = impactRows;
                }
                return {
                  i: s.key,
                  x: Number.isFinite(s.x) ? s.x : 0,
                  y: Number.isFinite(s.y) ? s.y : i * 5,
                  w: Number.isFinite(s.w) ? s.w : Math.min(12, Math.max(3, (s.cols || 4) * 3)),
                  h: computed ?? (Number.isFinite(s.h) ? s.h : 5),
                  minW: 3, minH: 2,
                };
              });
              // Custom block layout items (keyed by blk id). Migrate legacy `cols`.
              const _blockLayoutItems = blocks.map((b, i) => {
                const w = Number.isFinite(b?.w) ? b.w : (b?.cols ? Math.min(12, Math.max(2, b.cols * 3)) : 6);
                const h = Number.isFinite(b?.h) ? b.h : 4;
                const x = Number.isFinite(b?.x) ? b.x : 0;
                const y = Number.isFinite(b?.y) ? b.y : (_sectionLayoutItems.length + i) * 4;
                return { i: String(b?.id || `blk_${i}`), x, y, w, h, minW: 2, minH: 2 };
              });
              const _sectionKeySet = new Set(_visibleSections.map((s) => s.key));

              return (
              <>
              <BlockGrid
                className="jw-block-grid"
                style={{ marginTop: 28 }}
                cols={12}
                rowHeight={28}
                margin={[16, 16]}
                isDraggable
                isResizable
                draggableHandle=".blk-drag-handle"
                resizeHandles={['se']}
                // A size the user chose is a decision. Recording it here stops
                // the auto-fit from silently undoing it on the next render.
                onResizeStop={(_layout, _oldItem, newItem) => {
                  if (!newItem || !newItem.i) return;
                  // Marked in state rather than a ref so the choice is saved
                  // with the layout and survives a reload.
                  setSectionLayout((prev) => prev.map((sec) => (
                    sec.key === newItem.i ? { ...sec, h: newItem.h, hUser: true } : sec
                  )));
                }}
                layout={[..._sectionLayoutItems, ..._blockLayoutItems]}
                onLayoutChange={(nl) => {
                  const byId = {};
                  nl.forEach((l) => { byId[l.i] = l; });
                  // Built-in sections -> sectionLayout (localStorage).
                  setSectionLayout((prev) => {
                    let ch = false;
                    const u = prev.map((s) => {
                      const l = byId[s.key];
                      if (!l || !_sectionKeySet.has(s.key)) return s;
                      if (s.x !== l.x || s.y !== l.y || s.w !== l.w || s.h !== l.h) ch = true;
                      return { ...s, x: l.x, y: l.y, w: l.w, h: l.h };
                    });
                    return ch ? u : prev;
                  });
                  // Custom blocks -> display_overrides.custom_blocks.
                  let blkChanged = false;
                  const updatedBlocks = blocks.map((b) => {
                    const l = byId[String(b?.id)];
                    if (!l) return b;
                    if (b.x !== l.x || b.y !== l.y || b.w !== l.w || b.h !== l.h) blkChanged = true;
                    return { ...b, x: l.x, y: l.y, w: l.w, h: l.h };
                  });
                  if (blkChanged) updateBlocks(updatedBlocks);
                }}
              >
              {_visibleSections.map((section, idx) => {
                const isCollapsed = false;

                const toggleCollapse = () => {
                  setSectionLayout((prev) =>
                    prev.map((s, i) => i === idx ? { ...s, collapsed: !s.collapsed } : s)
                  );
                };

                const toggleSize = () => {
                  setSectionLayout((prev) =>
                    prev.map((s, i) => i === idx ? { ...s, cols: s.cols === 2 ? 1 : 2 } : s)
                  );
                };

                const handleDragStart = (e) => {
                  dragSectionRef.current = idx;
                  e.dataTransfer.effectAllowed = 'move';
                };

                const clearDropIndicator = (el) => {
                  el.style.borderTop = '';
                  el.style.borderLeft = '';
                  el.style.borderRight = '';
                  delete el.dataset.dropAfter;
                };

                const handleDragOver = (e) => {
                  e.preventDefault();
                  const rect = e.currentTarget.getBoundingClientRect();
                  const isAfter = e.clientX > rect.left + rect.width / 2;
                  e.currentTarget.dataset.dropAfter = isAfter ? '1' : '0';
                  if (isAfter) {
                    e.currentTarget.style.borderRight = '2px solid #a0036c';
                    e.currentTarget.style.borderLeft = '';
                  } else {
                    e.currentTarget.style.borderLeft = '2px solid #a0036c';
                    e.currentTarget.style.borderRight = '';
                  }
                  e.currentTarget.style.borderTop = '';
                };

                const handleDragLeave = (e) => {
                  clearDropIndicator(e.currentTarget);
                };

                const handleDrop = (e) => {
                  e.preventDefault();
                  const isAfter = e.currentTarget.dataset.dropAfter === '1';
                  clearDropIndicator(e.currentTarget);
                  const fromIdx = dragSectionRef.current;
                  if (fromIdx === null || fromIdx === idx) return;
                  setSectionLayout((prev) => {
                    const next = [...prev];
                    const [moved] = next.splice(fromIdx, 1);
                    const targetIdx = idx > fromIdx ? idx - 1 : idx;
                    next.splice(isAfter ? targetIdx + 1 : targetIdx, 0, moved);
                    return next;
                  });
                  dragSectionRef.current = null;
                };

                const sectionLabel = section.key.startsWith(CRITERION_SECTION_PREFIX)
                  ? ((rendered?.evidence_profile?.criteria || []).find(
                      (c) => c.key === section.key.slice(CRITERION_SECTION_PREFIX.length),
                    )?.label || section.label)
                  : section.label;

                return (
                  <div
                    key={section.key}
                    // Flat, not a card, so the canvas reads as a page rather
                    // than a grid of cards on a card. But flat also removed the
                    // only cue that a section could be resized, so the tile
                    // shows a faint outline on hover: enough to find the corner
                    // handle, not enough to reinstate the card look.
                    className="jw-section-tile"
                    style={{ height:'100%', boxSizing:'border-box', background:'#fff', border:'1px solid #e4e9f0', borderRadius:8, padding:'12px 16px', display:'flex', flexDirection:'column', overflow:'hidden' }}
                  >
                    {/* Section header bar */}
                    <div style={{
                      display:'flex', alignItems:'center', gap:8,
                      padding:'2px 0 8px', marginBottom: 0,
                      cursor:'default', borderBottom:'1px solid #e6eaf2',
                    }}>
                      {/* Drag handle */}
                      <span className="blk-drag-handle" style={{ fontSize:14, color:'#cbd5e1', cursor:'grab', userSelect:'none' }} title="Drag to move">⠿</span>
                      {/* Label */}
                      <span style={{
                        fontSize:11, fontWeight:600, color:'#64748b',
                        letterSpacing:'0.06em', textTransform:'uppercase', flex:1,
                      }}>
                        {sectionLabel}
                      </span>
                      {/* Lock badge */}
                      {section.locked && (
                        <span style={{
                          padding:'1px 6px', background:'#f1f5f9', borderRadius:6,
                          fontSize:9, color:'#94a3b8',
                        }}>LOCKED</span>
                      )}
                      {/* Dimensions-specific: inner bar column picker */}
                      {section.key === 'dimensions' && (
                        <div
                          style={{ display:'flex', gap:2, flexShrink:0, alignItems:'center' }}
                          title={`Bars: ${section.dimCols ?? 2} column${(section.dimCols ?? 2) > 1 ? 's' : ''}`}
                        >
                          {[1,2].map((n) => (
                            <button
                              key={n}
                              type="button"
                              onClick={() => setSectionLayout(prev => prev.map((s) => s.key === 'dimensions' ? { ...s, dimCols: n } : s))}
                              title={n === 1 ? '1-column bars' : '2-column bars'}
                              style={{
                                width:9, height:14, borderRadius:2, border:'none', cursor:'pointer', padding:0,
                                background: n <= (section.dimCols ?? 2) ? '#0f172a' : '#e2e8f0',
                                transition:'background 0.1s',
                              }}
                            />
                          ))}
                        </div>
                      )}
                    </div>

                    {/* Section content — scrolls within the tile */}
                    <div style={{ overflow:'auto', flex:1, paddingTop:8 }}>
                      {section.key === 'score' && (
                        <div style={{ display:'flex', alignItems:'center', gap:24 }}>
                          <div style={{ position:'relative', width:96, height:96 }}>
                            <svg width="96" height="96" viewBox="0 0 96 96">
                              <circle cx="48" cy="48" r="36" fill="none" stroke="#e6eaf2" strokeWidth="8" />
                              <circle
                                cx="48" cy="48" r="36" fill="none" stroke={ringColor} strokeWidth="8"
                                strokeDasharray={2 * Math.PI * 36}
                                strokeDashoffset={(1 - score / 100) * 2 * Math.PI * 36}
                                strokeLinecap="round"
                                transform="rotate(-90 48 48)"
                              />
                            </svg>
                            <div style={{ position:'absolute', inset:0, display:'flex', alignItems:'center', justifyContent:'center', fontSize:26, fontWeight:600, color:'#0f172a' }}>
                              {score}
                            </div>
                          </div>
                          <div>
                            <div style={{ fontSize:11, fontWeight:600, color:ringColor, letterSpacing:'0.06em', textTransform:'uppercase' }}>{category}</div>
                            <div style={{ fontSize:18, fontWeight:600, color:'#0f172a', marginTop:4 }}>Decision Case Strength</div>
                            <div style={{ fontSize:12, color:'#64748b', marginTop:2 }}>Support for the current case · not outcome probability</div>
                          </div>
                        </div>
                      )}

                      {section.key === 'impact' && (
                        <DecisionImpactReport threadId={threadId} onMeasure={measureImpact} />
                      )}

                      {section.key === 'confidence' && (
                        <DecisionConfidenceCard
                          only="summary"
                          profile={rendered?.evidence_profile || null}
                          exposure={decisionExposure}
                          optionName={rendered?.project_name || null}
                          summary={decisionExposure?.summaries?.[rendered?.project_name] || null}
                          acceptedExposures={acceptedExposures}
                        />
                      )}

                      {section.key.startsWith(CRITERION_SECTION_PREFIX) && (
                        <DecisionConfidenceCard
                          only="criterion"
                          criterionKey={section.key.slice(CRITERION_SECTION_PREFIX.length)}
                          profile={rendered?.evidence_profile || null}
                          optionName={rendered?.project_name || scorecardId}
                          editable
                          onEditNarrative={setCriterionNarrative}
                          onRestoreNarrative={restoreCriterionNarrative}
                          acceptedExposures={acceptedExposures}
                        />
                      )}

                      {section.key === 'executive' && (
                        <EditableText
                          multiline
                          value={rendered?.executive_summary || ''}
                          onCommit={(v) => setOverride('executive_summary', v)}
                          style={{ fontSize:14, color:'#334155', lineHeight:1.6 }}
                        />
                      )}

                      {section.key === 'dimensions' && (
                        <DimensionBars
                          dims={rendered?.dimensions || {}}
                          gateKeys={(rendered?.rubric?.criteria || []).filter((c) => c?.gate).map((c) => c.key)}
                          cols={section.dimCols ?? 2}
                          dimOrder={section.dimOrder
                            ?? (Array.isArray(rendered?.rubric?.criteria)
                              ? rendered.rubric.criteria.filter((c) => c && !c.gate).map((c) => c?.key).filter(Boolean)
                              : null)}
                          onReorder={(newOrder) => setSectionLayout(prev =>
                            prev.map((s) => s.key === 'dimensions' ? { ...s, dimOrder: newOrder } : s)
                          )}
                        />
                      )}

                      {section.key === 'risks' && (
                        // Was a textarea of newline-joined descriptions, which
                        // discarded probability, impact, impact category,
                        // mitigation, mitigation cost and residual risk at the
                        // point of display, and destroyed them permanently on
                        // the first edit. Wording stays editable; the numbers
                        // are no longer reachable from here.
                        <RiskRegister
                          risks={rendered?.top_risks}
                          editable
                          onEdit={setRiskNarrative}
                          onRestore={restoreRiskNarrative}
                          optionName={rendered?.project_name || scorecardId}
                          acceptedExposures={acceptedExposures}
                          onAcceptExposure={acceptRiskExposure}
                        />
                      )}

                      {section.key === 'scenario' && (
                        <EditableText
                          multiline
                          value={recommendedScenario || ''}
                          onCommit={(v) => setOverride('recommended_scenario', v && v.trim() ? v.trim() : null)}
                          style={{ fontSize:13, color:ringColor, lineHeight:1.65, fontStyle:'italic', whiteSpace:'pre-line' }}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
              {/* Custom blocks render as children of the SAME grid (above) so they
                  can sit beside built-in sections; their layout is split out in the
                  grid's onLayoutChange. */}
              {blocks.map((blk, bi) => {
                        const blockType = String(blk?.type || 'text');
                        const baseStyle = { height:'100%', boxSizing:'border-box', borderRadius:10, padding:'10px 12px', display:'flex', flexDirection:'column', overflow:'hidden' };
                        const containerStyle = blockType === 'callout'
                          ? { ...baseStyle, background:`${accent}0d`, border:`1px solid ${accent}33`, borderLeft:`3px solid ${accent}` }
                          : { ...baseStyle, background:'#fff', border:'1px solid #e6eaf2' };
                        const bodyStyle = blockType === 'quote'
                          ? { fontSize:13.5, color:'#334155', lineHeight:1.6, whiteSpace:'pre-line', fontStyle:'italic', borderLeft:'3px solid #e6eaf2', paddingLeft:12, overflow:'auto', flex:1 }
                          : { fontSize:13, color:'#334155', lineHeight:1.6, whiteSpace:'pre-line', overflow:'auto', flex:1 };
                        return (
                          <div key={String(blk?.id || bi)} style={containerStyle}>
                            <div style={{ display:'flex', alignItems:'center', gap:8, marginBottom:6 }}>
                              <span className="blk-drag-handle" style={{ fontSize:14, color:'#cbd5e1', cursor:'grab', userSelect:'none' }} title="Drag to move">⠿</span>
                              <div style={{ flex:1, minWidth:0 }}>
                                <EditableText
                                  value={blk?.heading || ''}
                                  onCommit={(v) => updateBlocks(blocks.map((b, i) => i === bi ? { ...b, heading: v } : b))}
                                  style={{ fontSize:11, fontWeight:600, color: blockType === 'callout' ? accent : '#64748b', letterSpacing:'0.06em', textTransform:'uppercase', display:'block' }}
                                />
                              </div>
                              {confirmDeleteBlockId === (blk?.id || bi) ? (
                                <span data-scorecard-export-hide style={{ display:'flex', alignItems:'center', gap:6, flexShrink:0 }}>
                                  <span style={{ fontSize:11, color:'#94a3b8' }}>Delete?</span>
                                  <button onClick={() => { updateBlocks(blocks.filter((_, i) => i !== bi)); setConfirmDeleteBlockId(null); }} title="Confirm delete" style={{ border:'none', background:'transparent', color:'#dc2626', cursor:'pointer', fontSize:12, fontWeight:600, padding:2 }}>Yes</button>
                                  <button onClick={() => setConfirmDeleteBlockId(null)} title="Keep" style={{ border:'none', background:'transparent', color:'#64748b', cursor:'pointer', fontSize:12, padding:2 }}>No</button>
                                </span>
                              ) : (
                                <button data-scorecard-export-hide onClick={() => setConfirmDeleteBlockId(blk?.id || bi)} title="Remove block" onMouseEnter={(e) => { e.currentTarget.style.color = '#94a3b8'; }} onMouseLeave={(e) => { e.currentTarget.style.color = '#cbd5e1'; }} style={{ border:'none', background:'transparent', color:'#cbd5e1', cursor:'pointer', fontSize:14, lineHeight:1, padding:2, flexShrink:0 }}>×</button>
                              )}
                            </div>
                            <EditableText
                              multiline
                              value={blk?.body || ''}
                              onCommit={(v) => updateBlocks(blocks.map((b, i) => i === bi ? { ...b, body: v } : b))}
                              style={bodyStyle}
                            />
                          </div>
                        );
                      })}
              </BlockGrid>
              <div data-scorecard-export-hide style={{ position:'relative', marginTop: 12 }}>
                    <button
                      onClick={() => setAddBlockMenuOpen((o) => !o)}
                      style={{ border:'1px dashed #c7d2da', background:'#fff', color:'#475569', borderRadius:8, padding:'8px 14px', fontSize:13, cursor:'pointer', fontWeight:500, display:'inline-flex', alignItems:'center', gap:6 }}
                    >+ Add block <span style={{ fontSize:10, opacity:0.7 }}>▾</span></button>
                    {addBlockMenuOpen && (
                      <>
                        <div onClick={() => setAddBlockMenuOpen(false)} style={{ position:'fixed', inset:0, zIndex:40 }} />
                        <div style={{ position:'absolute', top:'calc(100% + 6px)', left:0, zIndex:41, background:'#fff', border:'1px solid #e6eaf2', borderRadius:10, boxShadow:'0 8px 24px rgba(22,31,59,0.12)', minWidth:210, padding:6, display:'flex', flexDirection:'column' }}>
                          {BLOCK_TYPES.map((t) => (
                            <button
                              key={t.key}
                              onClick={() => { addBlock(t.key); setAddBlockMenuOpen(false); }}
                              onMouseEnter={(e) => { e.currentTarget.style.background = '#f5f7fa'; }}
                              onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}
                              style={{ textAlign:'left', padding:'8px 10px', border:'none', background:'transparent', borderRadius:6, cursor:'pointer' }}
                            >
                              <div style={{ fontSize:13, color:'#0f172a', fontWeight:500 }}>{t.label}</div>
                              <div style={{ fontSize:11, color:'#94a3b8', marginTop:1 }}>{t.hint}</div>
                            </button>
                          ))}
                        </div>
                      </>
                    )}
                  </div>
              </>
              );
            })()}

            {/* Footer hint */}
            <div data-scorecard-export-hide style={{
              marginTop:32, paddingTop:18, borderTop:'1px solid #e6eaf2',
              fontSize:12, color:'#64748b',
            }}>
              Click any heading, summary, risk, or scenario above to edit, or “+ Add block” to add your own section. Only the score and dimensions stay locked — use the chat to rescore those.
            </div>
          </div>
          ) : (
          <div
            ref={scorecardExportRef}
            data-scorecard-export
            // The scorecard IS the one-pager: same template as the share link
            // and the PDF. White background stays — this node is the export root.
            style={{ maxWidth: 1240, margin: '0 auto', background: '#fff' }}
          >
            <OnePagerReport
              artifactType="scorecard"
              snapshot={workspaceReportSnapshot}
              title={displayTitle}
              canEdit={isScorecard}
              onSavePresentation={saveReportPresentation}
              notes={workspaceNotes}
              showActions={false}
              editing={reportEditing}
              onEditingChange={setReportEditing}
            />
          </div>
          )
          )}
        </div>
      </main>
    </div>
  );
}

// ── EditableText: click to inline-edit. onCommit fires on blur or Enter. ────
function EditableText({ value, onCommit, multiline = false, style }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value || '');

  useEffect(() => { setDraft(value || ''); }, [value]);

  const commit = () => {
    setEditing(false);
    if (draft !== value) onCommit?.(draft);
  };

  if (!editing) {
    return (
      <div
        onClick={() => setEditing(true)}
        title="Click to edit"
        style={{
          ...style,
          cursor:'text', borderRadius:6, padding:'2px 4px', margin:'-2px -4px',
          transition:'background 120ms',
        }}
        onMouseEnter={(e) => { e.currentTarget.style.background = '#f7f8fa'; }}
        onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; }}
      >
        {value || <span style={{ color:'#94a3b8' }}>Click to add…</span>}
      </div>
    );
  }

  if (multiline) {
    return (
      <textarea
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => { if (e.key === 'Escape') { setDraft(value || ''); setEditing(false); } }}
        style={{
          ...style,
          width:'100%', minHeight:90, border:'1px solid #c7d2da', borderRadius:6,
          padding:'8px 10px', resize:'vertical', fontFamily:'inherit',
        }}
      />
    );
  }

  return (
    <input
      autoFocus
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') { e.preventDefault(); commit(); }
        if (e.key === 'Escape') { setDraft(value || ''); setEditing(false); }
      }}
      style={{
        ...style,
        width:'100%', border:'1px solid #c7d2da', borderRadius:6, padding:'4px 8px',
        fontFamily:'inherit',
      }}
    />
  );
}

// ── DimensionBars: read-only score bars per dimension. ──────────────────────
// Labels and colors match the chat scorecard's renderScorecardCard so the
// workspace canvas reads identically. Risk dimensions show in orange; all
// other dimensions show in navy.
const _DIMENSION_LABELS = {
  strategic_alignment: 'Strategic fit',
  financial_viability: 'Cost efficiency',
  execution_readiness: 'Time-to-value',
  risk_profile: 'Execution risk',
  market_opportunity: 'Market Opportunity',
  evidence_quality: 'Evidence Quality',
};
const _DIMENSION_ORDER = [
  'strategic_alignment',
  'financial_viability',
  'execution_readiness',
  'risk_profile',
  'market_opportunity',
  'evidence_quality',
];
const _RISK_DIMENSIONS = new Set(['risk_profile']);

function DimensionBars({ dims, cols = 2, dimOrder, onReorder, gateKeys = [] }) {
  const dragDimRef = useRef(null);
  const gateKeySet = new Set((gateKeys || []).map(String));

  if (!dims || typeof dims !== 'object') return null;
  let ordered = _DIMENSION_ORDER
    .map((key) => ({ key, dim: dims[key] }))
    .filter(({ key, dim }) => !gateKeySet.has(String(key)) && dim && typeof dim === 'object');
  for (const [key, dim] of Object.entries(dims)) {
    if (!gateKeySet.has(String(key)) && !_DIMENSION_LABELS[key] && dim && typeof dim === 'object') {
      ordered.push({ key, dim });
    }
  }
  if (ordered.length === 0) return null;

  if (dimOrder && dimOrder.length > 0) {
    const map = new Map(ordered.map((d) => [d.key, d]));
    const reordered = dimOrder.map((k) => map.get(k)).filter(Boolean);
    for (const d of ordered) {
      if (!dimOrder.includes(d.key)) reordered.push(d);
    }
    ordered = reordered;
  }

  return (
    <div style={{ display:'grid', gridTemplateColumns:`repeat(${cols}, 1fr)`, gap:'14px 32px' }}>
      {ordered.map(({ key, dim }, dimIdx) => {
        const score = Number(dim?.score || 0);
        // Prefer the payload's own label (custom rubric); fall back to the built-in map.
        const label = dim?.label
          || _DIMENSION_LABELS[key]
          || key.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase());
        // Custom rubric criteria carry their own is_risk flag; otherwise use the built-in set.
        const isRisk = (dim && typeof dim.is_risk === 'boolean') ? dim.is_risk : _RISK_DIMENSIONS.has(key);
        const barColor = isRisk ? COLOR_RISK_ORANGE : COLOR_NAVY;

        const handleDimDragStart = (e) => {
          dragDimRef.current = dimIdx;
          e.dataTransfer.effectAllowed = 'move';
          e.stopPropagation();
        };
        const handleDimDragOver = (e) => {
          if (!onReorder) return;
          e.preventDefault();
          e.stopPropagation();
          const rect = e.currentTarget.getBoundingClientRect();
          const isAfter = e.clientX > rect.left + rect.width / 2;
          e.currentTarget.dataset.dropAfter = isAfter ? '1' : '0';
          e.currentTarget.style.borderRight = isAfter ? '2px solid #a0036c' : '';
          e.currentTarget.style.borderLeft = isAfter ? '' : '2px solid #a0036c';
        };
        const handleDimDragLeave = (e) => {
          e.currentTarget.style.borderLeft = '';
          e.currentTarget.style.borderRight = '';
          delete e.currentTarget.dataset.dropAfter;
        };
        const handleDimDrop = (e) => {
          if (!onReorder) return;
          e.preventDefault();
          e.stopPropagation();
          const isAfter = e.currentTarget.dataset.dropAfter === '1';
          e.currentTarget.style.borderLeft = '';
          e.currentTarget.style.borderRight = '';
          delete e.currentTarget.dataset.dropAfter;
          const fromIdx = dragDimRef.current;
          if (fromIdx === null || fromIdx === dimIdx) return;
          const keys = ordered.map((d) => d.key);
          const [moved] = keys.splice(fromIdx, 1);
          const targetIdx = dimIdx > fromIdx ? dimIdx - 1 : dimIdx;
          keys.splice(isAfter ? targetIdx + 1 : targetIdx, 0, moved);
          onReorder(keys);
          dragDimRef.current = null;
        };

        return (
          <div
            key={key}
            draggable={!!onReorder}
            onDragStart={handleDimDragStart}
            onDragOver={handleDimDragOver}
            onDragLeave={handleDimDragLeave}
            onDrop={handleDimDrop}
            style={{ cursor: onReorder ? 'grab' : 'default', padding:'2px 0' }}
          >
            <div style={{ display:'flex', justifyContent:'space-between', fontSize:13, color:'#0f172a', marginBottom:6 }}>
              <span>{label}</span>
              <span style={{ fontFamily:'JetBrains Mono, monospace', fontSize:12, color:'#475569' }}>
                {Math.round(score)}<span style={{ color:'#94a3b8' }}>/100</span>
              </span>
            </div>
            <div style={{ height:6, background:'#eef2f6', borderRadius:3, overflow:'hidden' }}>
              <div style={{ height:'100%', width:`${score}%`, background:barColor, borderRadius:3 }} />
            </div>
          </div>
        );
      })}
    </div>
  );
}
