import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { FontAwesomeIcon } from '@fortawesome/react-fontawesome';
import {
  faTable,
  faThLarge,
  faArrowUpRightFromSquare,
  faBoxArchive,
  faDownload,
  faFolderOpen,
} from '@fortawesome/free-solid-svg-icons';
import { API_BASE } from '../../config/apiBase';
import { authFetch, buildAuthHeaders } from '../../shared/auth/http';
import SkeletonBlock from '../../shared/components/SkeletonLoader';
import EmptyState from '../../homeSections/homeUi/EmptyState';
import './Projects.css';
import AppMenu from '../shared/AppMenu';
import Button from '../../shared/ui/Button';
import JaspenAiDrawer from '../Workspace/JaspenAiDrawer';
import { sendPageAssistantMessage } from '../shared/pageAssistant';

const STATUS_OPTIONS = ['All', 'Active', 'Completed', 'Archived'];
const GROUP_OPTIONS = ['None', 'Category', 'Status'];

function authHeaders(method = 'GET') {
  return buildAuthHeaders({ 'Content-Type': 'application/json' }, method);
}

function parseDateValue(value) {
  const ts = new Date(value || 0).getTime();
  return Number.isFinite(ts) ? ts : 0;
}

function scoreCategory(score) {
  if (!Number.isFinite(score)) return 'Unknown';
  if (score >= 80) return 'Excellent';
  if (score >= 60) return 'Good';
  if (score >= 40) return 'Fair';
  return 'At Risk';
}

function categoryClass(category) {
  const normalized = String(category || '').toLowerCase();
  if (normalized === 'excellent') return 'is-excellent';
  if (normalized === 'good') return 'is-good';
  if (normalized === 'fair') return 'is-fair';
  if (normalized === 'at risk') return 'is-risk';
  return 'is-unknown';
}

function normalizeStatus(raw) {
  const status = String(raw || '').trim().toLowerCase();
  if (status === 'archived') return 'Archived';
  if (status === 'completed') return 'Completed';
  return 'Active';
}

function extractScore(session) {
  const result = session?.result && typeof session.result === 'object' ? session.result : {};
  const compat = result?.compat && typeof result.compat === 'object' ? result.compat : {};
  const candidates = [
    session?.score,
    session?.jaspen_score,
    result?.jaspen_score,
    result?.overall_score,
    result?.score,
    compat?.score,
  ];
  for (const value of candidates) {
    if (value == null || value === '') continue;
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return Math.round(parsed);
  }
  return null;
}

function csvEscape(value) {
  return `"${String(value ?? '').replace(/"/g, '""')}"`;
}

export default function Projects() {
  const navigate = useNavigate();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [projects, setProjects] = useState([]);
  const [viewMode, setViewMode] = useState('card');
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('All');
  const [groupBy, setGroupBy] = useState('None');
  const [sortBy, setSortBy] = useState('updated');
  const [sortDir, setSortDir] = useState('desc');
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [jaspenOpen, setJaspenOpen] = useState(false);
  const [assistantInput, setAssistantInput] = useState('');
  const [assistantBusy, setAssistantBusy] = useState(false);
  const [assistantSessionId, setAssistantSessionId] = useState(null);
  const [assistantMessages, setAssistantMessages] = useState([
    {
      role: 'assistant',
      text: 'I can help prioritize your project portfolio by score, status, and execution risk.',
    },
  ]);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await authFetch(`${API_BASE}/api/v1/team/projects`, {
        credentials: 'include',
        headers: authHeaders('GET'),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data?.success) {
        throw new Error(data?.error || `Failed to load projects (${res.status})`);
      }

      const rows = (Array.isArray(data.projects) ? data.projects : []).map((session) => {
        const threadId = String(session?.session_id || '').trim();
        const score = extractScore(session);
        const category = scoreCategory(score);
        const status = normalizeStatus(session?.status);
        const updatedAt = parseDateValue(session?.timestamp || session?.updated_at || session?.created);
        return {
          threadId,
          name: String(session?.name || session?.result?.project_name || `Thread ${threadId}`).trim(),
          score,
          category,
          status,
          updatedAt,
          updatedAtLabel: session?.timestamp || session?.updated_at || session?.created || null,
          // Carried so archiving can declare the version it is acting on. The
          // server requires this for shared organization projects.
          revision: Number.isFinite(Number(session?.revision)) ? Number(session.revision) : null,
          canEdit: session?.can_edit === true,
        };
      }).filter((item) => item.threadId);

      setProjects(rows);
      setSelectedIds(new Set());
    } catch (err) {
      setError(err?.message || 'Failed to load projects.');
      setProjects([]);
      setSelectedIds(new Set());
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  const filtered = useMemo(() => {
    let rows = [...projects];
    const query = search.trim().toLowerCase();
    if (query) rows = rows.filter((item) => item.name.toLowerCase().includes(query));
    if (statusFilter !== 'All') rows = rows.filter((item) => item.status === statusFilter);

    rows.sort((a, b) => {
      let left = '';
      let right = '';
      if (sortBy === 'name') {
        left = a.name.toLowerCase();
        right = b.name.toLowerCase();
      } else if (sortBy === 'score') {
        left = Number.isFinite(a.score) ? a.score : -1;
        right = Number.isFinite(b.score) ? b.score : -1;
      } else if (sortBy === 'status') {
        left = a.status;
        right = b.status;
      } else if (sortBy === 'category') {
        left = a.category;
        right = b.category;
      } else {
        left = a.updatedAt;
        right = b.updatedAt;
      }
      if (left < right) return sortDir === 'asc' ? -1 : 1;
      if (left > right) return sortDir === 'asc' ? 1 : -1;
      return 0;
    });
    return rows;
  }, [projects, search, statusFilter, sortBy, sortDir]);

  const grouped = useMemo(() => {
    if (groupBy === 'None') {
      return [{ key: 'all', label: 'All Projects', rows: filtered }];
    }
    const bucket = new Map();
    filtered.forEach((row) => {
      const key = groupBy === 'Category' ? row.category : row.status;
      if (!bucket.has(key)) bucket.set(key, []);
      bucket.get(key).push(row);
    });
    return Array.from(bucket.entries()).map(([key, rows]) => ({ key, label: key, rows }));
  }, [filtered, groupBy]);

  function toggleSort(column) {
    if (sortBy === column) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
      return;
    }
    setSortBy(column);
    setSortDir(column === 'updated' || column === 'score' ? 'desc' : 'asc');
  }

  function openProject(threadId) {
    const encoded = encodeURIComponent(String(threadId || '').trim());
    navigate(`/new?session_id=${encoded}&sid=${encoded}`);
  }

  function toggleSelected(threadId, checked) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (checked) next.add(threadId);
      else next.delete(threadId);
      return next;
    });
  }

  function toggleSelectAll(checked) {
    if (!checked) {
      setSelectedIds(new Set());
      return;
    }
    setSelectedIds(new Set(filtered.map((row) => row.threadId)));
  }

  async function archiveSelected() {
    if (!canArchiveSelection) return;
    setBulkBusy(true);
    setError('');
    try {
      const revisionByThread = new Map(projects.map((row) => [row.threadId, row.revision]));
      const updates = Array.from(selectedIds).map((threadId) => {
        const revision = revisionByThread.get(threadId);
        return authFetch(`${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}`, {
          method: 'PATCH',
          credentials: 'include',
          headers: authHeaders('PATCH'),
          body: JSON.stringify({
            status: 'archived',
            ...(revision != null ? { base_revision: revision } : {}),
          }),
        });
      });
      const responses = await Promise.all(updates);
      const conflicted = responses.filter((res) => res.status === 409);
      const failed = responses.filter((res) => !res.ok);
      if (conflicted.length) {
        // Reload so the list shows the current state. Deliberately NOT
        // re-issuing the archive against the newer revision.
        await loadProjects();
        throw new Error(
          `${conflicted.length} project(s) changed since this list was loaded. `
          + 'The list has been refreshed — review them and try again.'
        );
      }
      if (failed.length) {
        throw new Error(`Failed to archive ${failed.length} project(s).`);
      }
      await loadProjects();
    } catch (err) {
      setError(err?.message || 'Bulk archive failed.');
    } finally {
      setBulkBusy(false);
    }
  }

  async function archiveSingle(threadId) {
    const project = projects.find((row) => row.threadId === threadId);
    if (!project?.canEdit) return;
    setBulkBusy(true);
    setError('');
    try {
      const { revision } = project;
      const res = await authFetch(`${API_BASE}/api/v1/ai-agent/threads/${encodeURIComponent(threadId)}`, {
        method: 'PATCH',
        credentials: 'include',
        headers: authHeaders('PATCH'),
        body: JSON.stringify({
          status: 'archived',
          ...(revision != null ? { base_revision: revision } : {}),
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        if (res.status === 409) {
          // Refresh to the server's current state and stop. No automatic
          // retry: the newer version may be someone else's work.
          await loadProjects();
          throw new Error(
            data?.error
            || 'This project changed since the list was loaded. It has been refreshed — review it and try again.'
          );
        }
        throw new Error(data?.error || `Failed to archive project (${res.status})`);
      }
      await loadProjects();
    } catch (err) {
      setError(err?.message || 'Archive failed.');
    } finally {
      setBulkBusy(false);
    }
  }

  function exportSelected() {
    const selected = filtered.filter((row) => selectedIds.has(row.threadId));
    if (!selected.length) return;

    const header = ['Project Name', 'Thread ID', 'Jaspen Score', 'Category', 'Status', 'Last Updated'];
    const lines = selected.map((row) => [
      row.name,
      row.threadId,
      Number.isFinite(row.score) ? row.score : '',
      row.category,
      row.status,
      row.updatedAtLabel || '',
    ]);

    const csv = [header, ...lines]
      .map((line) => line.map(csvEscape).join(','))
      .join('\n');

    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `jaspen-projects-${new Date().toISOString().slice(0, 10)}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const allVisibleSelected = filtered.length > 0 && filtered.every((row) => selectedIds.has(row.threadId));
  const canArchiveSelection = selectedIds.size > 0
    && projects.filter((project) => selectedIds.has(project.threadId)).every((project) => project.canEdit);

  useEffect(() => {
    const observer = new MutationObserver(() => {
      if (document.body.classList.contains('jaspen-sidebar-open')) {
        setJaspenOpen(false);
      }
    });
    observer.observe(document.body, { attributes: true, attributeFilter: ['class'] });
    return () => observer.disconnect();
  }, []);

  const openJaspen = useCallback(() => {
    document.body.classList.remove('jaspen-sidebar-open');
    setJaspenOpen(true);
  }, []);

  const sendAssistant = useCallback(async () => {
    const text = String(assistantInput || '').trim();
    if (!text || assistantBusy) return;
    setAssistantInput('');
    await sendPageAssistantMessage({
      text,
      messages: assistantMessages,
      setMessages: setAssistantMessages,
      sessionId: assistantSessionId,
      setSessionId: setAssistantSessionId,
      setBusy: setAssistantBusy,
      viewContext: {
        current_view: 'projects',
        active_tab: viewMode,
        page_facts: [
          `Projects visible after filters: ${filtered.length}.`,
          `Total loaded projects: ${projects.length}.`,
          `Selected projects: ${selectedIds.size}.`,
          `Status filter: ${statusFilter}.`,
          `Group by: ${groupBy}.`,
          `Sort: ${sortBy} ${sortDir}.`,
          search.trim() ? `Search query: ${search.trim()}.` : '',
        ].filter(Boolean).join(' '),
      },
    });
  }, [assistantBusy, assistantInput, assistantMessages, assistantSessionId, filtered.length, groupBy, projects.length, search, selectedIds.size, sortBy, sortDir, statusFilter, viewMode]);

  return (
    <div className={`projects-page int-page${jaspenOpen ? ' drawer-open' : ''}`}>
      <AppMenu />
      <div className="projects-inner">
      <header className="projects-header">
        <div>
          <h1>Projects</h1>
          <p>Portfolio view of active and completed strategy projects.</p>
        </div>
        <div className="projects-header-actions">
          <Button
            iconOnly
            variant={viewMode === 'card' ? 'primary' : 'secondary'}
            onClick={() => setViewMode('card')}
            aria-label="Card view"
            aria-pressed={viewMode === 'card'}
          >
            <FontAwesomeIcon icon={faThLarge} />
          </Button>
          <Button
            iconOnly
            variant={viewMode === 'table' ? 'primary' : 'secondary'}
            onClick={() => setViewMode('table')}
            aria-label="Table view"
            aria-pressed={viewMode === 'table'}
          >
            <FontAwesomeIcon icon={faTable} />
          </Button>
        </div>
      </header>

      <section className="projects-filters">
        <input
          type="text"
          placeholder="Search by project name"
          aria-label="Search by project name"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        <select aria-label="Status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
          {STATUS_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
        </select>
        <select aria-label="Group by" value={groupBy} onChange={(event) => setGroupBy(event.target.value)}>
          {GROUP_OPTIONS.map((option) => <option key={option} value={option}>{option}</option>)}
        </select>
      </section>

      <section className="projects-bulk-actions">
        <label className="projects-select-all">
          <input
            type="checkbox"
            checked={allVisibleSelected}
            onChange={(event) => toggleSelectAll(event.target.checked)}
          />
          Select visible
        </label>
        <Button onClick={archiveSelected} disabled={!canArchiveSelection || bulkBusy}>
          <FontAwesomeIcon icon={faBoxArchive} /> Archive
        </Button>
        <Button onClick={exportSelected} disabled={!selectedIds.size}>
          <FontAwesomeIcon icon={faDownload} /> Export
        </Button>
      </section>

      {loading && (
        <section className="projects-skeleton" role="status" aria-live="polite" aria-label="Loading projects">
          <SkeletonBlock width="24%" height={14} />
          <div className="projects-skeleton-grid">
            {Array.from({ length: 6 }).map((_, idx) => (
              <article key={`projects-skeleton-${idx}`} className="projects-skeleton-card">
                <div className="projects-skeleton-card-top">
                  <SkeletonBlock width={20} height={20} />
                  <SkeletonBlock width={78} height={22} />
                </div>
                <SkeletonBlock width="62%" height={22} />
                <SkeletonBlock width="38%" height={14} />
                <SkeletonBlock width="30%" height={20} />
                <div className="projects-skeleton-actions">
                  <SkeletonBlock width={94} height={34} />
                  <SkeletonBlock width={106} height={34} />
                </div>
              </article>
            ))}
          </div>
        </section>
      )}
      {!loading && error && (
        <div className="projects-state projects-state-error" role="status" aria-live="polite">
          <p>{error}</p>
          <Button className="projects-retry-btn" onClick={loadProjects}>
            Retry
          </Button>
        </div>
      )}
      {!loading && !error && filtered.length === 0 && (
        <EmptyState
          className="projects-empty-state"
          title="No projects found"
          description="Adjust your filters or start a new workspace thread to generate projects."
          icon={<FontAwesomeIcon icon={faFolderOpen} />}
          action={(
            <div className="projects-empty-actions">
              <Button
                onClick={() => {
                  setSearch('');
                  setStatusFilter('All');
                  setGroupBy('None');
                  setSortBy('updated');
                  setSortDir('desc');
                }}
              >
                Reset filters
              </Button>
              <Button variant="primary" onClick={() => navigate('/new')}>
                Open Jaspen
              </Button>
            </div>
          )}
        />
      )}

      {!loading && !error && filtered.length > 0 && grouped.map((group) => (
        <section key={group.key} className="projects-group">
          {groupBy !== 'None' && <h2>{group.label}</h2>}

          {viewMode === 'card' ? (
            <div className="projects-card-grid">
              {group.rows.map((row) => (
                <article key={row.threadId} className="project-card">
                  <div className="project-card-top">
                    <label className="project-select">
                      <input
                        type="checkbox"
                        aria-label={`Select ${row.name}`}
                        checked={selectedIds.has(row.threadId)}
                        onChange={(event) => toggleSelected(row.threadId, event.target.checked)}
                      />
                    </label>
                    <span className={`project-status ${row.status.toLowerCase()}`}>{row.status}</span>
                  </div>
                  <h3>{row.name}</h3>
                  <p className="project-updated">Updated {row.updatedAtLabel ? new Date(row.updatedAtLabel).toLocaleString() : 'N/A'}</p>
                  <div className="project-card-meta">
                    <span className={`project-score-badge ${categoryClass(row.category)}`}>
                      {Number.isFinite(row.score) ? row.score : '—'}
                    </span>
                    <span>{row.category}</span>
                  </div>
                  <div className="project-card-actions">
                    <Button onClick={() => openProject(row.threadId)}>
                      <FontAwesomeIcon icon={faArrowUpRightFromSquare} /> Open
                    </Button>
                    {row.canEdit && <Button
                      onClick={() => archiveSingle(row.threadId)}
                      disabled={bulkBusy}
                    >
                      <FontAwesomeIcon icon={faBoxArchive} /> Archive
                    </Button>}
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <div className="projects-table-wrap">
              <table className="projects-table">
                <thead>
                  <tr>
                    <th scope="col"><span className="projects-visually-hidden">Select</span></th>
                    {[['name', 'Name'], ['score', 'Score'], ['status', 'Status'], ['category', 'Category'], ['updated', 'Last Updated']].map(([key, label]) => (
                      <th
                        key={key}
                        scope="col"
                        aria-sort={sortBy === key ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none'}
                      >
                        <Button variant="quiet" className="projects-sort" onClick={() => toggleSort(key)}>{label}</Button>
                      </th>
                    ))}
                    <th scope="col">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {group.rows.map((row) => (
                    <tr key={row.threadId}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Select ${row.name}`}
                          checked={selectedIds.has(row.threadId)}
                          onChange={(event) => toggleSelected(row.threadId, event.target.checked)}
                        />
                      </td>
                      <td>{row.name}</td>
                      <td>
                        <span className={`project-score-badge ${categoryClass(row.category)}`}>
                          {Number.isFinite(row.score) ? row.score : '—'}
                        </span>
                      </td>
                      <td><span className={`project-status ${row.status.toLowerCase()}`}>{row.status}</span></td>
                      <td>{row.category}</td>
                      <td>{row.updatedAtLabel ? new Date(row.updatedAtLabel).toLocaleString() : 'N/A'}</td>
                      <td>
                        <Button variant="accent-outline" aria-label={`Open ${row.name}`} onClick={() => openProject(row.threadId)}>Open</Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      ))}
      </div>
      <JaspenAiDrawer
        isOpen={jaspenOpen}
        onOpen={openJaspen}
        onClose={() => setJaspenOpen(false)}
        messages={assistantMessages}
        input={assistantInput}
        onInputChange={setAssistantInput}
        onSend={sendAssistant}
        busy={assistantBusy}
        starterPrompts={[
          'Which project should I do first?',
          'Show me projects with highest execution risk.',
        ]}
        placeholder="Ask Jaspen about projects..."
      />
    </div>
  );
}
