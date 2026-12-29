// ============================================================================
// File: ScoreDashboard.jsx
// Purpose: Render dynamic scorecard with AI Agent Enterprise Design System
// Colors: Navy (#161f3b), Magenta (#a0036c), Ice (#eff9fc)
// ============================================================================
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import { faChevronDown, faDownload, faGripVertical, faPencil, faPrint, faRedo, faSpinner, faTimes, faUndo } from '@fortawesome/free-solid-svg-icons';
import { ScoreDashboardSkeleton } from '../../shared/components/SkeletonLoader';
import DecisionConfidenceCard from './DecisionConfidenceCard';
import { assumptionText } from '../Sharing/reportModel';
import './ScoreDashboard.css';

const DEFAULT_CARD_LAYOUT = {
  score: { colSpan: 4, rowSpan: 1 },
  executive: { colSpan: 4, rowSpan: 1 },
  summary: { colSpan: 4, rowSpan: 1 },
  rationale: { colSpan: 4, rowSpan: 1 },
  financial: { colSpan: 4, rowSpan: 1 },
  scores: { colSpan: 4, rowSpan: 2 },
  risks: { colSpan: 4, rowSpan: 2 },
  recommendations: { colSpan: 4, rowSpan: 2 },
  decision: { colSpan: 4, rowSpan: 1 },
  investment: { colSpan: 4, rowSpan: 1 },
  'before-after': { colSpan: 4, rowSpan: 1 },
  npv: { colSpan: 4, rowSpan: 1 },
  valuation: { colSpan: 4, rowSpan: 1 },
  insights: { colSpan: 4, rowSpan: 1 },
  assumptions: { colSpan: 4, rowSpan: 1 },
};

const DEFAULT_CARD_ORDER = [
  'score',
  'executive',
  'scores',
  'summary',
  'rationale',
  'financial',
  'risks',
  'recommendations',
  'decision',
  'investment',
  'before-after',
  'npv',
  'valuation',
  'insights',
  'assumptions',
];

export default function ScoreDashboard({
  analysisResult,
  // Cross-option reversal, computed server-side from the peer set. A single
  // scorecard cannot establish it, so it arrives alongside the snapshots
  // rather than on the card.
  decisionExposure = null,
  // Props passed from parent workspace (kept for API compatibility)
  onOpenChat: _onOpenChat,
  onOpenScenario: _onOpenScenario,
  onSelectScorecard: _onSelectScorecard,
  onOpenThreadEdit: _onOpenThreadEdit,

  // Scorecard snapshot props
  scorecardSnapshots = [],
  selectedScorecardId = null,
  threadBundleId = null,
  scoreCommentary = null,
  canExportScorecardPdf = false,
  canExportScorecardPptx = false,
  canExportWbsCsv = false,
  canExportConversationPdf = false,
  canExportConversationMarkdown = false,
  exportBusyType = null,
  onExportScorecardPdf = null,
  onExportScorecardPptx = null,
  onExportWbsCsv = null,
  onExportConversationPdf = null,
  onExportConversationMarkdown = null,
  canUndoManualEdits = false,
  canRedoManualEdits = false,
  onUndoManualEdit = null,
  onRedoManualEdit = null,
  manualEditHistoryBusy = false,
  loading = false,
  drawerOpen = false,
  onEditField = null,
  editEnabled = false,
  // Shared/public view: no toolbar, drag, resize, or edit affordances.
  readOnly = false,
}) {
  const getGridColumns = useCallback(() => {
    if (typeof window === 'undefined') return 6;
    if (window.innerWidth <= 768) return 1;
    if (window.innerWidth <= 1024) return drawerOpen ? 2 : 4;
    if (window.innerWidth <= 1320) return drawerOpen ? 6 : 8;
    if (drawerOpen) return 8;
    return 12;
  }, [drawerOpen]);
  const [exportMenuOpen, setExportMenuOpen] = useState(false);
  const [expandedCategoryKeys, setExpandedCategoryKeys] = useState([]);
  const [cardOrder, setCardOrder] = useState([]);
  const [cardLayouts, setCardLayouts] = useState({});
  const [draggedCardKey, setDraggedCardKey] = useState(null);
  const [dragOverCardKey, setDragOverCardKey] = useState(null);
  const [dragOverPlacement, setDragOverPlacement] = useState('before');
  const [resizeState, setResizeState] = useState(null);
  const [gridColumns, setGridColumns] = useState(() => getGridColumns());
  const [editingCardKey, setEditingCardKey] = useState(null);
  const [editDraft, setEditDraft] = useState(null);
  const exportMenuRef = useRef(null);
  const dashboardGridRef = useRef(null);
  const cardLayoutsRef = useRef(DEFAULT_CARD_LAYOUT);
  // If snapshots are provided, render the selected snapshot as the source of truth.
  const selectedSnapshot = useMemo(() => {
    if (!Array.isArray(scorecardSnapshots) || !selectedScorecardId) return null;
    return scorecardSnapshots.find(s => s?.id === selectedScorecardId) || null;
  }, [scorecardSnapshots, selectedScorecardId]);

  const selectedScorecardLabel = useMemo(() => {
    if (selectedSnapshot?.label) return selectedSnapshot.label;
    if (selectedSnapshot?.isBaseline) return 'Baseline';
    if (selectedScorecardId) return 'Selected scorecard';
    return 'Current scorecard';
  }, [selectedSnapshot, selectedScorecardId]);

  const result = selectedSnapshot || analysisResult || {};
  const score = result.jaspen_score || 0;
  const initialScore = Number(result.initial_jaspen_score);
  const showInitialScore = Number.isFinite(initialScore) && Math.round(initialScore) !== Math.round(Number(score));
  const dataConfidence = Number(result.data_confidence);
  // Attached by the scoring engine (app/decision_confidence.py). Absent on
  // scorecards written before it existed, which is what keeps the old
  // confidence bar reachable as a fallback rather than leaving a blank space.
  const evidenceProfile = result.evidence_profile || null;
  const componentScores = useMemo(() => {
    const criteria = (result?.rubric?.criteria || result?.scoring_rubric?.criteria || []);
    const gateKeys = new Set(criteria.filter((item) => item?.gate).map((item) => String(item.key)));
    return Object.fromEntries(
      Object.entries(result.component_scores || {}).filter(([key]) => !gateKeys.has(String(key))),
    );
  }, [result.component_scores, result?.rubric?.criteria, result?.scoring_rubric?.criteria]);
  const componentRationale = useMemo(() => result.component_rationale || {}, [result.component_rationale]);
  const sectionProvenance = useMemo(() => result.section_provenance || {}, [result.section_provenance]);
  const financialImpact = useMemo(() => result.financial_impact || {}, [result.financial_impact]);
  const risks = useMemo(() => result.top_risks || result.risks || [], [result.top_risks, result.risks]);
  const recommendations = useMemo(() => result.recommendations || [], [result.recommendations]);
  const aiInsights = useMemo(() => (Array.isArray(result.ai_insights) ? result.ai_insights : []), [result.ai_insights]);
  const keyInsights = useMemo(() => (
    Array.isArray(result.key_insights)
      ? result.key_insights
      : typeof result.key_insights === 'string' && result.key_insights.trim()
      ? [result.key_insights.trim()]
      : []
  ), [result.key_insights]);
  const assumptions = useMemo(() => (
    Array.isArray(result.assumptions)
      ? result.assumptions.map((item) => String(assumptionText(item)).trim()).filter(Boolean)
      : []
  ), [result.assumptions]);

  // Before/After financial data
  const beforeAfter = useMemo(() => result.before_after_financials || {}, [result.before_after_financials]);
  const before = useMemo(() => beforeAfter.before || {}, [beforeAfter]);
  const after = useMemo(() => beforeAfter.after || {}, [beforeAfter]);

  const hasMeaningfulValue = (value) => {
    if (value === null || value === undefined || value === '') return false;
    if (Array.isArray(value)) return value.some(hasMeaningfulValue);
    if (typeof value === 'object') {
      return Object.entries(value).some(([key, inner]) => key !== '_numeric' && hasMeaningfulValue(inner));
    }
    return true;
  };

  // Investment Analysis
  const investmentAnalysis = useMemo(() => result.investment_analysis || {}, [result.investment_analysis]);
  const hasInvestmentData = hasMeaningfulValue(investmentAnalysis);

  // NPV/IRR Analysis
  const npvIrrAnalysis = useMemo(() => result.npv_irr_analysis || {}, [result.npv_irr_analysis]);
  const hasNpvData = hasMeaningfulValue(npvIrrAnalysis);

  // Valuation
  const valuation = useMemo(() => result.valuation || {}, [result.valuation]);
  const hasValuationData = hasMeaningfulValue(valuation);

  // Decision Framework (supports object or JSON string)
  const dfRaw =
    result.decision_framework ?? result.strategic_decision_framework ?? null;

  const decisionFramework =
    typeof dfRaw === 'string'
      ? (() => { try { return JSON.parse(dfRaw); } catch { return null; } })()
      : (dfRaw && typeof dfRaw === 'object' ? dfRaw : null);

  const hasDecisionData = hasMeaningfulValue(decisionFramework);
  const hasBeforeAfterData = hasMeaningfulValue(before) || hasMeaningfulValue(after);
  const hasComponentRationale = hasMeaningfulValue(componentRationale);

  const cleanNarrativeText = (value) => {
    const text = String(value || '')
      .replace(/\*\*/g, '')
      .replace(/^- /gm, '')
      .replace(/\s+/g, ' ')
      .trim();
    if (!text) return '';
    if (text.includes('?')) return '';
    if (/^before i generate/i.test(text)) return '';
    if (/^what is your specific goal/i.test(text)) return '';
    return text;
  };

  const commitEdit = useCallback(() => {
    if (!onEditField || editingCardKey === null) return;
    onEditField(editingCardKey, editDraft);
    setEditingCardKey(null);
    setEditDraft(null);
  }, [editingCardKey, editDraft, onEditField]);

  const cancelEdit = useCallback(() => {
    setEditingCardKey(null);
    setEditDraft(null);
  }, []);

  const buildSmartExplanations = () => {
    const fallbackByCategory = (key) => {
      if (!Object.prototype.hasOwnProperty.call(componentScores, key)) return 'Not enough information.';
      const provenance = sectionProvenance?.component_rationale || sectionProvenance?.component_scores;
      const byCategory = {
        financial_health: 'Scored from the current financial and value signals in the conversation. Add clearer budget, ROI, or savings detail if you want a sharper rationale here.',
        operational_efficiency: 'Scored from the operating model and workflow detail currently in the conversation. Add more process, capacity, or handoff context if you want a stronger explanation here.',
        market_position: 'Scored from the current market and strategic context. Add customer outcome, positioning, or competitive detail if you want a clearer rationale here.',
        execution_readiness: 'Scored from the team, sequencing, and delivery detail currently in the conversation. Add more ownership, timeline, and dependency context if you want a fuller rationale here.',
      };
      if (provenance === 'estimated') {
        return byCategory[key] || 'Estimated from the current conversation. Add more detail if you want a stronger rationale for this dimension.';
      }
      return byCategory[key] || 'Scored from the current context. Add more detail if you want a fuller explanation for this dimension.';
    };

    const byCategory = {
      financial_health: componentRationale.financial_health || fallbackByCategory('financial_health'),
      market_position: componentRationale.market_position || fallbackByCategory('market_position'),
      operational_efficiency: componentRationale.operational_efficiency || fallbackByCategory('operational_efficiency'),
      execution_readiness: componentRationale.execution_readiness || fallbackByCategory('execution_readiness'),
    };

    return { byCategory };
  };

  const getScoreLabel = (s) => {
    if (s >= 80) return 'Well supported';
    if (s >= 60) return 'Promising — validate gaps';
    if (s >= 40) return 'Not ready to commit';
    return 'Insufficient support';
  };

  const getScoreRatingClass = (s) => {
    if (s >= 80) return 'excellent';
    if (s >= 60) return 'good';
    if (s >= 40) return 'fair';
    return 'at-risk';
  };

  const formatLabel = (k) =>
    String(k || '')
      .replace(/_/g, ' ')
      .replace(/\b\w/g, (l) => l.toUpperCase());

  const scoreLabel = getScoreLabel(score);
  const scoreRatingClass = getScoreRatingClass(score);
  const smartExplanations = buildSmartExplanations();
  const exportOptions = useMemo(() => {
    const options = [];
    if (canExportScorecardPdf && onExportScorecardPdf) {
      options.push({
        key: 'pdf',
        label: 'Export PDF',
        onClick: () => onExportScorecardPdf({
          threadBundleId,
          scorecardId: selectedScorecardId,
          projectName: result.project_name || 'Untitled Idea',
        }),
      });
    }
    if (canExportScorecardPptx && onExportScorecardPptx) {
      options.push({
        key: 'pptx',
        label: 'Export PowerPoint',
        onClick: () => onExportScorecardPptx({
          threadBundleId,
          scorecardId: selectedScorecardId,
          projectName: result.project_name || 'Untitled Idea',
        }),
      });
    }
    return options;
  }, [
    canExportScorecardPdf,
    canExportScorecardPptx,
    onExportScorecardPdf,
    onExportScorecardPptx,
    threadBundleId,
    selectedScorecardId,
    result.project_name,
  ]);
  const hasExportMenu = Boolean(threadBundleId && exportOptions.length);

  useEffect(() => {
    if (!exportMenuOpen) return undefined;
    const handlePointerDown = (event) => {
      if (exportMenuRef.current && !exportMenuRef.current.contains(event.target)) {
        setExportMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    return () => document.removeEventListener('mousedown', handlePointerDown);
  }, [exportMenuOpen]);

  // Financial impact rows for the grid
  const financialGridItems = useMemo(() => {
    const priorityKeys = ['ebitda_at_risk', 'potential_loss', 'roi_opportunity', 'projected_ebitda', 'time_to_market_impact'];
    const items = [];

    priorityKeys.forEach((key) => {
      const rawValue = financialImpact?.[key];
      if (rawValue !== undefined && rawValue !== null && rawValue !== '') {
        items.push({
          label: formatLabel(key),
          value: String(rawValue),
        });
      }
    });

    if (items.length < 5) {
      Object.entries(financialImpact || {}).forEach(([key, value]) => {
        if (key === '_numeric') return;
        if (!priorityKeys.includes(key) && value !== null && value !== undefined && value !== '' && items.length < 5) {
          items.push({
            label: formatLabel(key),
            value: String(value),
          });
        }
      });
    }

    return items;
  }, [financialImpact]);

  const narrativeHighlights = useMemo(() => {
    const items = [];
    keyInsights.forEach((entry) => {
      const text = typeof entry === 'string'
        ? cleanNarrativeText(entry)
        : cleanNarrativeText(entry?.summary || entry?.title || entry?.description || '');
      if (text) items.push(text);
    });
    Object.values(componentRationale || {}).forEach((entry) => {
      const text = cleanNarrativeText(entry);
      if (text) items.push(text);
    });
    const commentaryOverall = cleanNarrativeText(scoreCommentary?.overall || '');
    if (commentaryOverall) items.push(commentaryOverall);
    return Array.from(new Set(items)).slice(0, 3);
  }, [scoreCommentary, componentRationale, keyInsights]);
  const executiveSummary = useMemo(() => {
    const direct = cleanNarrativeText(result.executive_summary || result.executive_narrative || '');
    if (direct) return direct;
    if (narrativeHighlights.length > 0) {
      return narrativeHighlights.slice(0, 2).join(' ');
    }
    return '';
  }, [result.executive_summary, result.executive_narrative, narrativeHighlights]);

  // Edit helpers — declared AFTER executiveSummary to avoid Temporal Dead Zone
  const normalizeListDraft = useCallback((items = [], fallbackField) => (
    Array.isArray(items)
      ? items.map((item) => {
          if (typeof item === 'string') return item;
          if (item && typeof item === 'object') return String(item[fallbackField] || item.title || item.description || '').trim();
          return '';
        }).filter(Boolean)
      : []
  ), []);

  const normalizeObjectDraft = useCallback((value) => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
    return Object.entries(value).reduce((acc, [key, raw]) => {
      if (!key || key === '_numeric') return acc;
      acc[key] = raw === null || raw === undefined ? '' : String(raw);
      return acc;
    }, {});
  }, []);

  const getEditInitialValue = useCallback((key) => {
    switch (key) {
      case 'executive':
        return executiveSummary || '';
      case 'summary':
        return normalizeListDraft(keyInsights, 'summary');
      case 'rationale':
        return normalizeObjectDraft(componentRationale);
      case 'risks':
        return normalizeListDraft(risks, 'risk');
      case 'recommendations':
        return normalizeListDraft(recommendations, 'action');
      case 'assumptions':
        return normalizeListDraft(assumptions, 'assumption');
      case 'financial':
        return normalizeObjectDraft(financialImpact);
      case 'decision':
        return normalizeObjectDraft(decisionFramework || {});
      case 'investment':
        return normalizeObjectDraft(investmentAnalysis);
      case 'npv':
        return normalizeObjectDraft(npvIrrAnalysis);
      case 'valuation':
        return normalizeObjectDraft(valuation);
      default:
        return null;
    }
  }, [
    assumptions,
    componentRationale,
    decisionFramework,
    executiveSummary,
    financialImpact,
    investmentAnalysis,
    keyInsights,
    normalizeListDraft,
    normalizeObjectDraft,
    npvIrrAnalysis,
    recommendations,
    risks,
    valuation,
  ]);

  const openEdit = useCallback((key) => {
    setEditingCardKey(key);
    setEditDraft(getEditInitialValue(key));
  }, [getEditInitialValue]);

  // Category scores with progress bar data
  const categoryScoreRows = useMemo(() => {
    const scoreMapping = {
      financial_health: { order: 1, color: 'navy' },
      execution_readiness: { order: 2, color: 'navy' },
      operational_efficiency: { order: 3, color: 'navy' },
      market_position: { order: 4, color: 'magenta' },
    };

    return Object.entries(componentScores)
      .map(([key, value]) => ({
        key,
        name: formatLabel(key),
        value: Number(value) || 0,
        description: smartExplanations.byCategory[key] || '',
        color: scoreMapping[key]?.color || 'navy',
        order: scoreMapping[key]?.order || 99,
      }))
      .sort((a, b) => a.order - b.order);
  }, [componentScores, smartExplanations]);

  // categoryScoreRows is rebuilt every render (smartExplanations is not
  // memoized), so this runs every render. Returning the SAME array when
  // nothing changed is what stops it from re-rendering forever.
  useEffect(() => {
    setExpandedCategoryKeys((current) => {
      const valid = current.filter((key) => categoryScoreRows.some((row) => row.key === key));
      return valid.length === current.length ? current : valid;
    });
  }, [categoryScoreRows]);

  const hasScores = categoryScoreRows.length > 0;
  const hasFinancialImpact = financialGridItems.length > 0;
  const hasAiInsights = aiInsights.length > 0;
  const hasNarrativeHighlights = narrativeHighlights.length > 0;
  const layoutStorageKey = useMemo(() => (
    `jaspen_scorecard_layout_v4:${threadBundleId || selectedScorecardId || result.analysis_id || result.id || result.thread_id || 'default'}`
  ), [threadBundleId, selectedScorecardId, result.analysis_id, result.id, result.thread_id]);
  const sizeStorageKey = useMemo(() => (
    `jaspen_scorecard_layout_sizes_v4:${threadBundleId || selectedScorecardId || result.analysis_id || result.id || result.thread_id || 'default'}`
  ), [threadBundleId, selectedScorecardId, result.analysis_id, result.id, result.thread_id]);

  useEffect(() => {
    const updateGridColumns = () => setGridColumns(getGridColumns());
    updateGridColumns();
    window.addEventListener('resize', updateGridColumns);
    return () => window.removeEventListener('resize', updateGridColumns);
  }, [getGridColumns]);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(layoutStorageKey);
      const parsed = raw ? JSON.parse(raw) : [];
      if (Array.isArray(parsed) && parsed.length > 0) {
        setCardOrder(parsed.filter((item) => typeof item === 'string'));
      } else {
        setCardOrder(DEFAULT_CARD_ORDER);
      }
    } catch {
      setCardOrder(DEFAULT_CARD_ORDER);
    }
  }, [layoutStorageKey]);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(sizeStorageKey);
      const parsed = raw ? JSON.parse(raw) : {};
      const nextLayouts = parsed && typeof parsed === 'object' ? parsed : DEFAULT_CARD_LAYOUT;
      cardLayoutsRef.current = nextLayouts;
      setCardLayouts(nextLayouts);
    } catch {
      cardLayoutsRef.current = DEFAULT_CARD_LAYOUT;
      setCardLayouts(DEFAULT_CARD_LAYOUT);
    }
  }, [sizeStorageKey]);

  const persistCardOrder = useCallback((nextOrder) => {
    setCardOrder(nextOrder);
    try {
      window.localStorage.setItem(layoutStorageKey, JSON.stringify(nextOrder));
    } catch {
      // ignore storage failures
    }
  }, [layoutStorageKey]);

  const persistCardLayouts = useCallback((nextLayouts) => {
    cardLayoutsRef.current = nextLayouts;
    setCardLayouts(nextLayouts);
    try {
      window.localStorage.setItem(sizeStorageKey, JSON.stringify(nextLayouts));
    } catch {
      // ignore storage failures
    }
  }, [sizeStorageKey]);

  const toggleCategoryRow = useCallback((key) => {
    setExpandedCategoryKeys((current) => (
      current.includes(key)
        ? current.filter((entry) => entry !== key)
        : [...current, key]
    ));
  }, []);

  const handleResizeStart = useCallback((event, key) => {
    const direction = event.currentTarget?.dataset?.direction || 'both';
    event.preventDefault();
    event.stopPropagation();
    const current = cardLayouts[key] || DEFAULT_CARD_LAYOUT[key] || { colSpan: 1, rowSpan: 1 };
    setResizeState({
      key,
      direction,
      startX: event.clientX,
      startY: event.clientY,
      startColSpan: current.colSpan,
      startRowSpan: current.rowSpan,
    });
  }, [cardLayouts]);

  useEffect(() => {
    if (!resizeState) return undefined;

    const handlePointerMove = (event) => {
      const deltaX = event.clientX - resizeState.startX;
      const deltaY = event.clientY - resizeState.startY;
      const nextColSpan = resizeState.direction === 'y'
        ? resizeState.startColSpan
        : Math.min(gridColumns, Math.max(1, resizeState.startColSpan + Math.round(deltaX / 80)));
      const nextRowSpan = resizeState.direction === 'x'
        ? resizeState.startRowSpan
        : Math.min(4, Math.max(1, resizeState.startRowSpan + Math.round(deltaY / 140)));

      setCardLayouts((current) => {
        const nextLayouts = {
          ...current,
          [resizeState.key]: {
            colSpan: nextColSpan,
            rowSpan: nextRowSpan,
          },
        };
        cardLayoutsRef.current = nextLayouts;
        return nextLayouts;
      });
    };

    const handlePointerUp = () => {
      setResizeState(null);
      persistCardLayouts(cardLayoutsRef.current);
    };

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp, { once: true });
    return () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
    };
  }, [gridColumns, resizeState, persistCardLayouts]);

  const renderMetricRows = (fields = []) => (
    <div className="metric-stack card-scroll">
      {fields.filter((field) => field?.value !== null && field?.value !== undefined && field?.value !== '').map((field) => (
        <div className="metric-row" key={field.key || field.label}>
          <span className="metric-label">{field.label}</span>
          <span className="metric-value">{field.value}</span>
        </div>
      ))}
    </div>
  );

  const sectionCards = useMemo(() => ([
    {
      key: 'score',
      title: 'Decision Case Strength',
      populated: true,
      priority: 0,
      render: () => (
        <div className="score-main-card card-shell card-score">
          <div className="score-circle">
            <span className="score-value">{score}</span>
            <span className="score-label">Decision case</span>
          </div>
          <div className="score-text">
            <h3>Decision Case Strength</h3>
            <span className={`score-rating ${scoreRatingClass}`}>{scoreLabel}</span>
            <div className="score-basis">Evidence-adjusted score</div>
            {showInitialScore && (
              <div className="score-initial">
                Initial assessment: <strong>{Math.round(initialScore)}</strong>/100. Evidence confidence caps reduce unsupported criteria before Jaspen calculates the displayed score.
              </div>
            )}
            {/* The "Data confidence" bar that lived here reported a bare
                percentage with no account of what it measured or what to do
                about it, which read as a system health meter rather than a
                finding. It is replaced by the Decision Confidence card below,
                which carries the evidence split, the exposure register and the
                resolution path. The bar remains only as a fallback for
                scorecards scored before evidence_profile existed. */}
            {!evidenceProfile && Number.isFinite(dataConfidence) && dataConfidence > 0 && (
              <div className="score-confidence">
                <span className="score-confidence-label">Data confidence</span>
                <div className="score-confidence-bar">
                  <div
                    className="score-confidence-fill"
                    style={{
                      width: `${Math.max(0, Math.min(100, dataConfidence))}%`,
                      background: dataConfidence >= 70 ? '#16a34a' : dataConfidence >= 45 ? '#d97706' : '#dc2626',
                    }}
                  />
                </div>
                <span className="score-confidence-pct">{Math.round(dataConfidence)}%</span>
              </div>
            )}
          </div>
        </div>
      ),
    },
    {
      // Directly under the score, because "how much should we trust this" is
      // the next question after "what is it", and every other card on this
      // dashboard assumes an answer to it.
      key: 'confidence',
      title: 'Evidence Confidence',
      populated: Boolean(evidenceProfile),
      priority: 0.5,
      render: () => (
        <DecisionConfidenceCard
          profile={evidenceProfile}
          exposure={decisionExposure}
          optionName={result.project_name || null}
        />
      ),
    },
    {
      key: 'executive',
      title: 'Executive Summary',
      populated: Boolean(executiveSummary),
      priority: 1,
      render: () => (
        editingCardKey === 'executive' ? (
          <div className="card-edit-mode">
            <textarea
              className="card-edit-textarea"
              value={typeof editDraft === 'string' ? editDraft : ''}
              onChange={(event) => setEditDraft(event.target.value)}
              rows={6}
              autoFocus
            />
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="executive-summary-card card-shell card-scroll">
            {executiveSummary
              ? executiveSummary.split(/\n\n+/).map((para, i) => (
                  <p key={i} className="executive-summary-text">{para.trim()}</p>
                ))
              : <p className="executive-summary-text">Keep describing your idea in the chat. The more context you share, the sharper this summary gets.</p>
            }
          </div>
        )
      ),
    },
    {
      key: 'summary',
      title: 'What drove this score',
      populated: hasNarrativeHighlights,
      priority: 2,
      render: () => (
        editingCardKey === 'summary' ? (
          <div className="card-edit-mode card-list-edit">
            {(Array.isArray(editDraft) ? editDraft : []).map((item, idx) => (
              <div className="card-edit-list-row" key={idx}>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof item === 'string' ? item : ''}
                  onChange={(event) => {
                    const next = [...(Array.isArray(editDraft) ? editDraft : [])];
                    next[idx] = event.target.value;
                    setEditDraft(next);
                  }}
                />
                <button
                  type="button"
                  className="card-edit-remove"
                  onClick={() => setEditDraft((Array.isArray(editDraft) ? editDraft : []).filter((_, i) => i !== idx))}
                >
                  ×
                </button>
              </div>
            ))}
            <button
              type="button"
              className="card-edit-add sc-btn sc-btn-ghost sc-btn-sm"
              onClick={() => setEditDraft([...(Array.isArray(editDraft) ? editDraft : []), ''])}
            >
              + Add narrative point
            </button>
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="summary-card card-shell card-scroll">
            {hasNarrativeHighlights ? (
              <div className="summary-list">
                {narrativeHighlights.map((item, idx) => (
                  <p key={`summary_${idx}`}>{item}</p>
                ))}
              </div>
            ) : (
              <p className="section-fallback-message">Share more about the business context, market, or team - Jaspen will explain what is driving the score.</p>
            )}
          </div>
        )
      ),
    },
    {
      key: 'rationale',
      title: 'Category Rationale',
      populated: hasComponentRationale,
      priority: 3,
      render: () => (
        editingCardKey === 'rationale' ? (
          <div className="card-edit-mode card-list-edit">
            {Object.entries((editDraft && typeof editDraft === 'object' && !Array.isArray(editDraft)) ? editDraft : {}).map(([key, value]) => (
              <div className="card-edit-list-row" key={key}>
                <div className="card-edit-label">{formatLabel(key)}</div>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof value === 'string' ? value : String(value || '')}
                  onChange={(event) => setEditDraft((prev) => ({
                    ...((prev && typeof prev === 'object' && !Array.isArray(prev)) ? prev : {}),
                    [key]: event.target.value,
                  }))}
                />
              </div>
            ))}
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="section-bullet-list">
            {Object.entries(componentRationale || {}).map(([key, value]) => (
              <div className="section-bullet-item" key={key}>
                <strong>{formatLabel(key)}:</strong> {String(value || '').trim() || 'Not enough information.'}
              </div>
            ))}
          </div>
        )
      ),
    },
    {
      key: 'financial',
      title: 'Financial Impact',
      populated: hasFinancialImpact,
      priority: 4,
      render: () => (
        editingCardKey === 'financial' ? (
          <div className="card-edit-mode card-list-edit">
            {Object.entries((editDraft && typeof editDraft === 'object' && !Array.isArray(editDraft)) ? editDraft : {}).map(([key, value]) => (
              <div className="card-edit-list-row" key={key}>
                <div className="card-edit-label">{formatLabel(key)}</div>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof value === 'string' ? value : String(value || '')}
                  onChange={(event) => setEditDraft((prev) => ({
                    ...((prev && typeof prev === 'object' && !Array.isArray(prev)) ? prev : {}),
                    [key]: event.target.value,
                  }))}
                />
              </div>
            ))}
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="financial-card card-shell card-scroll">
            {hasFinancialImpact ? (
              <div className="fi-grid">
                {financialGridItems.map((item, idx) => (
                  <div key={idx} className="fi-item">
                    <div className="fi-label">{item.label}</div>
                    <div className="fi-value">{item.value}</div>
                  </div>
                ))}
              </div>
            ) : (
              <p className="section-fallback-message">
                Not enough information to estimate financial impact yet.
              </p>
            )}
          </div>
        )
      ),
    },
    {
      key: 'scores',
      title: 'Category Scores',
      populated: hasScores,
      priority: 5,
      render: () => (
        <div className="scores-section scores-accordion">
          {categoryScoreRows.map((row) => (
            <div
              key={row.key}
              className={`score-row score-accordion-item ${expandedCategoryKeys.includes(row.key) ? 'expanded' : ''}`}
            >
              <button
                type="button"
                className="score-accordion-toggle"
                onClick={() => toggleCategoryRow(row.key)}
                aria-expanded={expandedCategoryKeys.includes(row.key)}
              >
                <span className="sr-name-wrap">
                  <span className="sr-name">{row.name}</span>
                  <span className={`sr-score-pill ${row.color}`}>{row.value}</span>
                </span>
                <FontAwesomeIcon
                  icon={faChevronDown}
                  className={`score-accordion-chevron ${expandedCategoryKeys.includes(row.key) ? 'expanded' : ''}`}
                />
              </button>
              {expandedCategoryKeys.includes(row.key) && (
                <div className="score-accordion-body">
                  <p className="sr-desc">{row.description}</p>
                </div>
              )}
            </div>
          ))}
        </div>
      ),
    },
    {
      key: 'recommendations',
      title: 'Recommendations',
      populated: recommendations.length > 0,
      priority: 6,
      render: () => (
        editingCardKey === 'recommendations' ? (
          <div className="card-edit-mode card-list-edit">
            {(Array.isArray(editDraft) ? editDraft : []).map((item, idx) => (
              <div className="card-edit-list-row" key={idx}>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof item === 'string' ? item : ''}
                  onChange={(event) => {
                    const next = [...(Array.isArray(editDraft) ? editDraft : [])];
                    next[idx] = event.target.value;
                    setEditDraft(next);
                  }}
                />
                <button
                  type="button"
                  className="card-edit-remove"
                  onClick={() => setEditDraft((Array.isArray(editDraft) ? editDraft : []).filter((_, i) => i !== idx))}
                >
                  ×
                </button>
              </div>
            ))}
            <button
              type="button"
              className="card-edit-add sc-btn sc-btn-ghost sc-btn-sm"
              onClick={() => setEditDraft([...(Array.isArray(editDraft) ? editDraft : []), ''])}
            >
              + Add recommendation
            </button>
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="recommendations-section">
            {recommendations.map((rec, idx) => {
              const recommendationText = typeof rec === 'string'
                ? rec
                : (rec.action || rec.title || rec.recommendation || rec.description || 'Not enough information.');
              const chips = [rec.expected_impact, rec.effort, rec.timeline].filter(Boolean);
              return (
                <div key={idx} className="rec-item">
                  <span className="rec-num">{idx + 1}</span>
                  <div className="rec-text">
                    <div className="section-item-title">{recommendationText}</div>
                    {chips.length > 0 && (
                      <div className="section-chip-row">
                        {chips.map((chip) => (
                          <span className="section-chip" key={`${idx}_${chip}`}>{chip}</span>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )
      ),
    },
    {
      key: 'risks',
      title: 'Where the Plan Is Exposed',
      populated: risks.length > 0,
      priority: 7,
      render: () => (
        editingCardKey === 'risks' ? (
          <div className="card-edit-mode card-list-edit">
            {(Array.isArray(editDraft) ? editDraft : []).map((item, idx) => (
              <div className="card-edit-list-row" key={idx}>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof item === 'string' ? item : ''}
                  onChange={(event) => {
                    const next = [...(Array.isArray(editDraft) ? editDraft : [])];
                    next[idx] = event.target.value;
                    setEditDraft(next);
                  }}
                />
                <button
                  type="button"
                  className="card-edit-remove"
                  onClick={() => setEditDraft((Array.isArray(editDraft) ? editDraft : []).filter((_, i) => i !== idx))}
                >
                  ×
                </button>
              </div>
            ))}
            <button
              type="button"
              className="card-edit-add sc-btn sc-btn-ghost sc-btn-sm"
              onClick={() => setEditDraft([...(Array.isArray(editDraft) ? editDraft : []), ''])}
            >
              + Add risk
            </button>
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="risks-section">
            {risks.map((risk, idx) => {
              const riskText = typeof risk === 'string'
                ? risk
                : (risk.risk || risk.title || risk.description || 'Not enough information.');
              const chips = [
                risk.probability,
                risk.impact_category ? formatLabel(risk.impact_category) : null,
                risk.impact_dollars || risk.impact,
                risk.residual_risk ? `Residual: ${risk.residual_risk}` : null,
              ].filter(Boolean);
              return (
                <div key={idx} className="risk-item">
                  <span className="ri-num">{idx + 1}</span>
                  <div className="ri-text">
                    <div className="section-item-title">{riskText}</div>
                    {chips.length > 0 && (
                      <div className="section-chip-row">
                        {chips.map((chip) => (
                          <span className="section-chip" key={`${idx}_${chip}`}>{chip}</span>
                        ))}
                      </div>
                    )}
                    {typeof risk === 'object' && risk.mitigation && (
                      <div className="section-inline-note">Mitigation: {risk.mitigation}</div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )
      ),
    },
    {
      key: 'decision',
      title: 'Decision Framework',
      populated: hasDecisionData,
      priority: 8,
      render: () => (
        editingCardKey === 'decision' ? (
          <div className="card-edit-mode card-list-edit">
            {Object.entries((editDraft && typeof editDraft === 'object' && !Array.isArray(editDraft)) ? editDraft : {}).map(([key, value]) => (
              <div className="card-edit-list-row" key={key}>
                <div className="card-edit-label">{formatLabel(key)}</div>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof value === 'string' ? value : String(value || '')}
                  onChange={(event) => setEditDraft((prev) => ({
                    ...((prev && typeof prev === 'object' && !Array.isArray(prev)) ? prev : {}),
                    [key]: event.target.value,
                  }))}
                />
              </div>
            ))}
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="decision-section">
            {decisionFramework?.go_no_go && (
              <div className="decision-row">
                <span className="dr-criteria">Decision</span>
                <span className="dr-status">
                  <span className={`badge ${
                    decisionFramework.go_no_go === 'GO'
                      ? 'badge-success'
                      : decisionFramework.go_no_go === 'CONDITIONAL'
                      ? 'badge-warning'
                      : 'badge-danger'
                  }`}>
                    {decisionFramework.go_no_go}
                  </span>
                </span>
                <span className="dr-desc">{decisionFramework.key_condition || 'Decision outcome derived from the current scorecard context.'}</span>
              </div>
            )}
            {decisionFramework?.confidence_level && (
              <div className="decision-row">
                <span className="dr-criteria">Confidence</span>
                <span className="dr-status">{decisionFramework.confidence_level}</span>
                <span className="dr-desc">Confidence in the current recommendation.</span>
              </div>
            )}
            {decisionFramework?.downside_scenario && (
              <div className="decision-row">
                <span className="dr-criteria">Downside</span>
                <span className="dr-desc">{decisionFramework.downside_scenario}</span>
              </div>
            )}
            {decisionFramework?.upside_scenario && (
              <div className="decision-row">
                <span className="dr-criteria">Upside</span>
                <span className="dr-desc">{decisionFramework.upside_scenario}</span>
              </div>
            )}
          </div>
        )
      ),
    },
    {
      key: 'investment',
      title: 'Investment Analysis',
      populated: hasInvestmentData,
      priority: 9,
      render: () => (
        editingCardKey === 'investment' ? (
          <div className="card-edit-mode card-list-edit">
            {Object.entries((editDraft && typeof editDraft === 'object' && !Array.isArray(editDraft)) ? editDraft : {}).map(([key, value]) => (
              <div className="card-edit-list-row" key={key}>
                <div className="card-edit-label">{formatLabel(key)}</div>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof value === 'string' ? value : String(value || '')}
                  onChange={(event) => setEditDraft((prev) => ({
                    ...((prev && typeof prev === 'object' && !Array.isArray(prev)) ? prev : {}),
                    [key]: event.target.value,
                  }))}
                />
              </div>
            ))}
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : renderMetricRows([
        { key: 'investment', label: 'Total Investment Required', value: investmentAnalysis.total_investment_required },
        { key: 'annual-return', label: 'Expected Annual Return', value: investmentAnalysis.expected_annual_return },
        { key: 'payback', label: 'Payback Period', value: investmentAnalysis.payback_period },
        { key: 'inaction', label: 'Cost of Inaction', value: investmentAnalysis.cost_of_inaction },
      ])),
    },
    {
      key: 'before-after',
      title: 'Before vs After',
      populated: hasBeforeAfterData,
      priority: 10,
      render: () => renderMetricRows([
        { key: 'before-revenue', label: 'Revenue (Before)', value: before.revenue },
        { key: 'after-revenue', label: 'Revenue (After)', value: after.revenue },
        { key: 'before-ebitda', label: 'EBITDA (Before)', value: before.ebitda },
        { key: 'after-ebitda', label: 'EBITDA (After)', value: after.ebitda },
        { key: 'before-margin', label: 'Margin (Before)', value: before.margin },
        { key: 'after-margin', label: 'Margin (After)', value: after.margin },
      ]),
    },
    {
      key: 'npv',
      title: 'NPV & IRR Analysis',
      populated: hasNpvData,
      priority: 11,
      render: () => (
        editingCardKey === 'npv' ? (
          <div className="card-edit-mode card-list-edit">
            {Object.entries((editDraft && typeof editDraft === 'object' && !Array.isArray(editDraft)) ? editDraft : {}).map(([key, value]) => (
              <div className="card-edit-list-row" key={key}>
                <div className="card-edit-label">{formatLabel(key)}</div>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof value === 'string' ? value : String(value || '')}
                  onChange={(event) => setEditDraft((prev) => ({
                    ...((prev && typeof prev === 'object' && !Array.isArray(prev)) ? prev : {}),
                    [key]: event.target.value,
                  }))}
                />
              </div>
            ))}
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : renderMetricRows([
        { key: 'npv', label: '3-Year NPV', value: npvIrrAnalysis.npv_3_year },
        { key: 'irr', label: 'Internal Rate of Return (IRR)', value: npvIrrAnalysis.irr },
        { key: 'discount-rate', label: 'Discount Rate', value: npvIrrAnalysis.discount_rate_used },
        { key: 'break-even', label: 'Break-even Month', value: npvIrrAnalysis.break_even_month },
      ])),
    },
    {
      key: 'valuation',
      title: 'Valuation',
      populated: hasValuationData,
      priority: 12,
      render: () => (
        editingCardKey === 'valuation' ? (
          <div className="card-edit-mode card-list-edit">
            {Object.entries((editDraft && typeof editDraft === 'object' && !Array.isArray(editDraft)) ? editDraft : {}).map(([key, value]) => (
              <div className="card-edit-list-row" key={key}>
                <div className="card-edit-label">{formatLabel(key)}</div>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof value === 'string' ? value : String(value || '')}
                  onChange={(event) => setEditDraft((prev) => ({
                    ...((prev && typeof prev === 'object' && !Array.isArray(prev)) ? prev : {}),
                    [key]: event.target.value,
                  }))}
                />
              </div>
            ))}
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : renderMetricRows([
        { key: 'enterprise-value', label: 'Enterprise Value', value: valuation.enterprise_value },
        { key: 'multiple', label: 'Multiple', value: valuation.multiple !== null && valuation.multiple !== undefined && valuation.multiple !== '' ? `${valuation.multiple}x` : null },
        { key: 'basis', label: 'Basis', value: valuation.basis },
        { key: 'comparables', label: 'Comparable Range', value: valuation.comparable_range },
      ])),
    },
    {
      key: 'insights',
      title: 'AI Insights',
      populated: hasAiInsights,
      priority: 13,
      render: () => (
        <div className="insights-section">
          {aiInsights.slice(0, 5).map((entry, idx) => {
            const summary =
              String(entry?.summary || entry?.insight?.insight_text || '').trim() ||
              'Insight generated from uploaded data.';
            const fileName = String(entry?.file_name || entry?.insight?.file_name || '').trim();
            return (
              <div key={`${fileName || 'ins'}_${idx}`} className="ins-item">
                <div className="ins-meta">{fileName || `Insight ${idx + 1}`}</div>
                <div className="ins-text">{summary}</div>
              </div>
            );
          })}
        </div>
      ),
    },
    {
      key: 'assumptions',
      title: 'What Would Sharpen This Score',
      populated: assumptions.length > 0,
      priority: 14,
      render: () => (
        editingCardKey === 'assumptions' ? (
          <div className="card-edit-mode card-list-edit">
            {(Array.isArray(editDraft) ? editDraft : []).map((item, idx) => (
              <div className="card-edit-list-row" key={idx}>
                <input
                  type="text"
                  className="card-edit-input"
                  value={typeof item === 'string' ? item : ''}
                  onChange={(event) => {
                    const next = [...(Array.isArray(editDraft) ? editDraft : [])];
                    next[idx] = event.target.value;
                    setEditDraft(next);
                  }}
                />
                <button
                  type="button"
                  className="card-edit-remove"
                  onClick={() => setEditDraft((Array.isArray(editDraft) ? editDraft : []).filter((_, i) => i !== idx))}
                >
                  ×
                </button>
              </div>
            ))}
            <button
              type="button"
              className="card-edit-add sc-btn sc-btn-ghost sc-btn-sm"
              onClick={() => setEditDraft([...(Array.isArray(editDraft) ? editDraft : []), ''])}
            >
              + Add assumption
            </button>
            <div className="card-edit-actions">
              <button type="button" className="sc-btn sc-btn-primary sc-btn-sm" onClick={commitEdit}>Save</button>
              <button type="button" className="sc-btn sc-btn-secondary sc-btn-sm" onClick={cancelEdit}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="section-bullet-list">
            {assumptions.map((item, idx) => (
              <div className="section-bullet-item" key={`assumption_${idx}`}>{item}</div>
            ))}
          </div>
        )
      ),
    },
  ]), [
    assumptions,
    before,
    after,
    componentRationale,
    dataConfidence,
    categoryScoreRows,
    decisionExposure,
    decisionFramework,
    evidenceProfile,
    executiveSummary,
    expandedCategoryKeys,
    financialGridItems,
    hasFinancialImpact,
    hasNarrativeHighlights,
    hasAiInsights,
    hasBeforeAfterData,
    hasComponentRationale,
    hasDecisionData,
    hasInvestmentData,
    hasNpvData,
    hasScores,
    hasValuationData,
    investmentAnalysis,
    initialScore,
    narrativeHighlights,
    npvIrrAnalysis,
    editDraft,
    editingCardKey,
    cancelEdit,
    commitEdit,
    openEdit,
    recommendations,
    result.project_name,
    risks,
    score,
    scoreLabel,
    scoreRatingClass,
    showInitialScore,
    aiInsights,
    toggleCategoryRow,
    valuation,
  ]);

  const orderedSectionCards = useMemo(() => {
    const populatedCards = sectionCards
      .filter((section) => section.populated)
      .sort((a, b) => a.priority - b.priority);

    if (cardOrder.length === 0) return populatedCards;

    const rank = new Map(cardOrder.map((key, idx) => [key, idx]));
    return [...populatedCards].sort((a, b) => {
      const aRank = rank.has(a.key) ? rank.get(a.key) : cardOrder.length + a.priority;
      const bRank = rank.has(b.key) ? rank.get(b.key) : cardOrder.length + b.priority;
      return aRank - bRank;
    });
  }, [sectionCards, cardOrder]);

  const moveCard = useCallback((sourceKey, targetKey, placement = 'before') => {
    if (!sourceKey || !targetKey || sourceKey === targetKey) return;
    const orderedKeys = orderedSectionCards.map((section) => section.key);
    const next = orderedKeys.filter((key) => key !== sourceKey);
    const targetIndex = next.indexOf(targetKey);
    if (targetIndex === -1) return;
    const insertIndex = placement === 'after' ? targetIndex + 1 : targetIndex;
    next.splice(insertIndex, 0, sourceKey);
    persistCardOrder(next);
  }, [orderedSectionCards, persistCardOrder]);

  if (loading) {
    return <div className="score-dashboard-container"><ScoreDashboardSkeleton /></div>;
  }

  if (!selectedSnapshot && !analysisResult) return <div className="score-dashboard-container"><div className="empty-state"><p>Start a conversation to get your Jaspen Score - describe your idea, and the AI will build your scorecard.</p></div></div>;

  return (
    <div className={`score-dashboard-container ${drawerOpen ? 'drawer-open' : ''} ${readOnly ? 'is-read-only' : ''}`} data-project-name={result.project_name || 'Strategy Scorecard'}>
        {!readOnly && <div className="score-toolbar">
          <div className="score-toolbar-copy">
            <span className="score-toolbar-kicker">{selectedSnapshot ? 'Selected scorecard' : 'Current scorecard'}</span>
            <span className="score-toolbar-title">{selectedScorecardLabel}</span>
          </div>
          <div className="score-toolbar-actions">
            {(onUndoManualEdit || onRedoManualEdit) && (
              <div className="score-history-actions">
                <button
                  type="button"
                  className="sc-btn sc-btn-secondary sc-btn-sm"
                  onClick={() => onUndoManualEdit && onUndoManualEdit()}
                  disabled={!canUndoManualEdits || manualEditHistoryBusy}
                  aria-disabled={!canUndoManualEdits || manualEditHistoryBusy}
                  title="Undo latest scorecard edit"
                >
                  <FontAwesomeIcon icon={faUndo} />
                  Undo
                </button>
                <button
                  type="button"
                  className="sc-btn sc-btn-secondary sc-btn-sm"
                  onClick={() => onRedoManualEdit && onRedoManualEdit()}
                  disabled={!canRedoManualEdits || manualEditHistoryBusy}
                  aria-disabled={!canRedoManualEdits || manualEditHistoryBusy}
                  title="Redo latest scorecard edit"
                >
                  <FontAwesomeIcon icon={faRedo} />
                  Redo
                </button>
              </div>
            )}
            {hasExportMenu && (
              <div className="sc-export-wrap" ref={exportMenuRef}>
              <button
                type="button"
                className="sc-btn sc-btn-secondary sc-btn-sm"
                onClick={() => window.print()}
              >
                <FontAwesomeIcon icon={faPrint} />
                Print
              </button>
              <button
                type="button"
                className="sc-btn sc-btn-secondary sc-btn-sm"
                onClick={() => setExportMenuOpen((open) => !open)}
                disabled={Boolean(exportBusyType)} aria-disabled={Boolean(exportBusyType)}
              >
                <FontAwesomeIcon icon={Boolean(exportBusyType) ? faSpinner : faDownload} spin={Boolean(exportBusyType)} />
                {Boolean(exportBusyType) ? 'Exporting…' : 'Export'}
                {!exportBusyType && <FontAwesomeIcon icon={faChevronDown} />}
              </button>
              {exportMenuOpen && (
                <div className="sc-export-menu">
                  {exportOptions.map((option) => (
                    <button
                      key={option.key}
                      type="button"
                      className="sc-export-option"
                      disabled={Boolean(exportBusyType)} aria-disabled={Boolean(exportBusyType)}
                      onClick={() => {
                        setExportMenuOpen(false);
                        option.onClick();
                      }}
                    >
                      {exportBusyType === option.key ? 'Exporting…' : option.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
            )}
          </div>
        </div>}
        <div className={`score-body-grid unified-layout ${drawerOpen ? 'drawer-open' : ''}`} ref={dashboardGridRef}>
          {orderedSectionCards.map((section) => (
            <section
              key={section.key}
              className={`score-section-card ${dragOverCardKey === section.key ? 'is-drag-target' : ''} ${dragOverCardKey === section.key ? `drag-placement-${dragOverPlacement}` : ''}`}
              onDragOver={readOnly ? undefined : (event) => {
                event.preventDefault();
                event.dataTransfer.dropEffect = 'move';
                const rect = event.currentTarget.getBoundingClientRect();
                const horizontalPlacement = event.clientX < rect.left + rect.width / 2 ? 'before' : 'after';
                if (dragOverPlacement !== horizontalPlacement) {
                  setDragOverPlacement(horizontalPlacement);
                }
                if (draggedCardKey && draggedCardKey !== section.key && dragOverCardKey !== section.key) {
                  setDragOverCardKey(section.key);
                }
              }}
              onDrop={readOnly ? undefined : (event) => {
                const sourceKey = draggedCardKey || event.dataTransfer.getData('text/plain');
                moveCard(sourceKey, section.key, dragOverPlacement);
                setDraggedCardKey(null);
                setDragOverCardKey(null);
                setDragOverPlacement('before');
              }}
              onDragLeave={() => {
                if (dragOverCardKey === section.key) {
                  setDragOverCardKey(null);
                  setDragOverPlacement('before');
                }
              }}
              style={{
                gridColumn: `span ${Math.max(1, Math.min(gridColumns, (cardLayouts[section.key] || DEFAULT_CARD_LAYOUT[section.key] || { colSpan: 4 }).colSpan || 4))}`,
                gridRow: `span ${Math.max(1, Math.min(4, (cardLayouts[section.key] || DEFAULT_CARD_LAYOUT[section.key] || { rowSpan: 1 }).rowSpan || 1))}`,
              }}
            >
              <div
                className={`section-card-head ${draggedCardKey === section.key ? 'is-dragging' : ''}`}
                draggable={!readOnly}
                title={readOnly ? undefined : 'Drag card to reorder'}
                aria-label={readOnly ? undefined : `Drag ${section.title} card to reorder`}
                onDragStart={(event) => {
                  setDraggedCardKey(section.key);
                  setDragOverCardKey(null);
                  setDragOverPlacement('before');
                  event.dataTransfer.effectAllowed = 'move';
                  event.dataTransfer.setData('text/plain', section.key);
                }}
                onDragEnd={() => {
                  setDraggedCardKey(null);
                  setDragOverCardKey(null);
                  setDragOverPlacement('before');
                }}
              >
                <span className="section-card-title">{section.title}</span>
                <div className="section-card-head-actions">
                  {editEnabled && onEditField && ['executive', 'summary', 'rationale', 'financial', 'risks', 'recommendations', 'decision', 'investment', 'npv', 'valuation', 'assumptions'].includes(section.key) && (
                    <button
                      type="button"
                      className={`card-edit-btn ${editingCardKey === section.key ? 'active' : ''}`}
                      title={editingCardKey === section.key ? 'Cancel edit' : 'Edit this card'}
                      onClick={(event) => {
                        event.stopPropagation();
                        if (editingCardKey === section.key) {
                          cancelEdit();
                        } else {
                          openEdit(section.key);
                        }
                      }}
                    >
                      <FontAwesomeIcon icon={editingCardKey === section.key ? faTimes : faPencil} />
                    </button>
                  )}
                  {!readOnly && (
                    <div
                      className={`card-drag-handle ${draggedCardKey === section.key ? 'is-dragging' : ''}`}
                      aria-hidden="true"
                    >
                      <FontAwesomeIcon icon={faGripVertical} />
                    </div>
                  )}
                </div>
              </div>
              <div className="section-card-body">{section.render()}</div>
              {!readOnly && <div
                className="card-resize-handle-x"
                data-direction="x"
                onPointerDown={(event) => handleResizeStart(event, section.key)}
                title="Drag to resize width"
              />}
              {!readOnly && <div
                className="card-resize-handle"
                data-direction="both"
                onPointerDown={(event) => handleResizeStart(event, section.key)}
                title="Drag to resize"
              />}
            </section>
          ))}
        </div>
    </div>
  );
}
