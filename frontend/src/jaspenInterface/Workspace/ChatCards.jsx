import React from 'react';

// Deterministic cards shown in the conversation. They render application
// state (the stored rubric, a step that failed, a choice that needs the
// user's confirmation) so the AI never has to type it out, and code never
// writes the conversation.

const C = {
  navy: '#161f3b',
  ink: '#5a6585',
  line: '#e6eaf2',
  track: '#eef1f6',
  rose: '#a0036c',
  roseTint: '#fbeaf3',
  green: '#0e6b3f',
  greenTint: '#e8f5ee',
  red: '#b42318',
  redTint: '#fff5f5',
  redLine: '#f3d0d0',
};

const cardStyle = {
  background: '#fff',
  border: `1px solid ${C.line}`,
  borderRadius: 12,
  padding: '14px 16px',
  maxWidth: 560,
  fontFamily: "'Inter Tight', system-ui, sans-serif",
};

const eyebrowStyle = {
  fontFamily: 'JetBrains Mono, monospace',
  fontSize: 10.5,
  letterSpacing: '0.08em',
  textTransform: 'uppercase',
  fontWeight: 600,
  color: C.rose,
};

function ActionButtons({ actions, onSendText, primaryFirst = true, onAction = null, busyAction = null }) {
  if (!actions?.length || !onSendText) return null;
  return (
    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 12 }}>
      {actions.map((action, index) => {
        const primary = primaryFirst && index === 0;
        // An app action (for example approving the rubric) runs directly; any other action is a message.
        const direct = Boolean(action.action && onAction);
        const busy = direct && busyAction === action.action;
        return (
          <button
            key={action.value || action.label}
            type="button"
            disabled={busy}
            aria-busy={busy || undefined}
            onClick={() => (direct ? onAction(action) : onSendText(action.value || action.label))}
            style={{
              padding: '7px 14px',
              borderRadius: 8,
              border: `1px solid ${primary ? C.rose : '#cbd5e1'}`,
              background: primary ? C.rose : '#fff',
              color: primary ? '#fff' : C.navy,
              fontSize: 12.5,
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            {action.label}
          </button>
        );
      })}
    </div>
  );
}

const RUBRIC_STATUS = {
  approved: { label: 'Approved', color: C.green, tint: C.greenTint },
  used: { label: 'Used to score', color: C.navy, tint: C.track },
  proposed: { label: 'Proposed', color: C.rose, tint: C.roseTint },
};

export function RubricCard({ data, onSendText = null, showActions = false, onApproveRubric = null }) {
  const [busyAction, setBusyAction] = React.useState(null);
  const criteria = Array.isArray(data?.criteria) ? data.criteria : [];
  if (!criteria.length) return null;
  const status = RUBRIC_STATUS[data?.status] || RUBRIC_STATUS.proposed;
  const weighted = criteria.filter((row) => !row.gate);
  const gates = criteria.filter((row) => row.gate);
  return (
    <div style={cardStyle} data-card="rubric">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, marginBottom: 10 }}>
        <span style={eyebrowStyle}>{data?.kit_label ? `${data.kit_label} rubric` : 'Scoring rubric'}</span>
        <span style={{
          fontSize: 11, fontWeight: 600, color: status.color, background: status.tint,
          borderRadius: 999, padding: '2px 9px',
        }}
        >
          {status.label}
        </span>
      </div>
      <div style={{ display: 'grid', gap: 7 }}>
        {weighted.map((row) => (
          <div key={row.label} style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 120px 40px', alignItems: 'center', gap: 10 }}>
            <span style={{ fontSize: 13, color: C.navy, minWidth: 0 }}>
              {row.label}
              {row.description && (
                <span style={{ display: 'block', fontSize: 12, color: C.ink }}>{row.description}</span>
              )}
            </span>
            <span style={{ height: 6, borderRadius: 3, background: C.track, overflow: 'hidden' }}>
              <span style={{ display: 'block', height: '100%', width: `${Math.max(0, Math.min(100, row.weight_pct || 0))}%`, background: C.navy }} />
            </span>
            <span style={{ fontSize: 12.5, color: C.navy, fontWeight: 600, textAlign: 'right' }}>{row.weight_pct}%</span>
          </div>
        ))}
      </div>
      {gates.length > 0 && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: `1px solid ${C.line}` }}>
          <div style={{ fontSize: 11.5, color: C.ink, marginBottom: 6 }}>Required checks (pass or fail, not weighted)</div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {gates.map((row) => (
              <span key={row.label} style={{ fontSize: 12, color: C.navy, border: `1px solid ${C.line}`, borderRadius: 999, padding: '3px 10px' }}>
                {row.label}
                {row.description && <span style={{ display: 'block' }}>{row.description}</span>}
              </span>
            ))}
          </div>
        </div>
      )}
      {showActions && (
        <ActionButtons
          actions={data?.actions}
          onSendText={onSendText}
          busyAction={busyAction}
          onAction={onApproveRubric && data?.version ? async (action) => {
            if (action.action !== 'approve_rubric') {
              onSendText(action.value || action.label);
              return;
            }
            setBusyAction(action.action);
            try {
              await onApproveRubric(data.version);
            } finally {
              setBusyAction(null);
            }
          } : null}
        />
      )}
      {/* Always present, so a screen reader announces the approval when it appears. */}
      <div role="status" aria-live="polite">
        {data?.status === 'approved' && (
          <span style={{ display: 'inline-block', marginTop: 12, padding: '7px 0', fontSize: 12.5, fontWeight: 600, color: C.green }}>
            Approved
          </span>
        )}
      </div>
    </div>
  );
}

export function StatusCard({ data, onSendText = null, showRetry = false }) {
  const message = String(data?.message || '').trim();
  if (!message) return null;
  // "info": nothing went wrong, the user just needs to choose (for example,
  // which option they meant). "error": a step failed and can be retried.
  const info = data?.tone === 'info';
  const choices = Array.isArray(data?.actions) ? data.actions : [];
  const palette = info
    ? { line: C.line, bg: C.track, text: C.navy }
    : { line: C.redLine, bg: C.redTint, text: C.red };
  return (
    <div
      role={info ? 'status' : 'alert'}
      data-card="status"
      style={{
        maxWidth: 560, padding: '9px 12px', borderRadius: 8,
        border: `1px solid ${palette.line}`, background: palette.bg, color: palette.text,
        fontSize: 12.5, lineHeight: 1.4,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
        <span style={{ flex: 1, minWidth: 0 }}>{message}</span>
        {!choices.length && showRetry && data?.retry_message && onSendText && (
          <button
            type="button"
            onClick={() => onSendText(data.retry_message)}
            style={{
              flex: '0 0 auto', padding: '5px 12px', borderRadius: 6,
              border: `1px solid ${palette.text}`, background: '#fff', color: palette.text,
              fontSize: 12, fontWeight: 600, cursor: 'pointer',
            }}
          >
            Retry
          </button>
        )}
      </div>
      {showRetry && <ActionButtons actions={choices} onSendText={onSendText} primaryFirst={false} />}
    </div>
  );
}

export function ReceiptsCard({ data }) {
  const items = (Array.isArray(data?.items) ? data.items : []).map((item) => String(item || '').trim()).filter(Boolean);
  if (!items.length) return null;
  return (
    <ul data-card="receipts" style={{ listStyle: 'none', margin: 0, padding: 0, maxWidth: 560, display: 'grid', gap: 3 }}>
      {items.map((item) => (
        <li key={item} style={{ display: 'flex', gap: 7, fontSize: 12, color: C.ink, lineHeight: 1.45 }}>
          <span aria-hidden="true" style={{ color: C.green, fontWeight: 700 }}>✓</span>
          <span>{item}</span>
        </li>
      ))}
    </ul>
  );
}

export function ConfirmCard({ data, onSendText = null, showActions = false }) {
  if (data?.kind === 'decision_override') {
    const listed = Array.isArray(data.options) && data.options.length
      ? data.options
      : [{ option_name: data.option_name, override_of: data.override_of, failed_check_labels: data.failed_check_labels }];
    return (
      <div style={cardStyle} data-card="confirm">
        <div style={{ ...eyebrowStyle, marginBottom: 8 }}>Override</div>
        {listed.map((item, index) => {
          const checks = Array.isArray(item?.failed_check_labels) ? item.failed_check_labels.filter(Boolean) : [];
          return (
            <div key={`${item?.option_name || 'option'}-${index}`} style={{ marginTop: index ? 10 : 0 }}>
              <div style={{ fontSize: 13.5, color: C.navy, lineHeight: 1.5 }}>
                Moving forward with <strong>{item?.option_name || 'this option'}</strong>
              </div>
              <div style={{ fontSize: 12, color: C.ink, marginTop: 4 }}>
                {item?.override_of === 'decline'
                  ? "Overrides Jaspen's No-Bid."
                  : `Overrides a failed required check${checks.length ? `: ${checks.join(', ')}` : ''}.`}
              </div>
            </div>
          );
        })}
        {showActions && <ActionButtons actions={data?.actions} onSendText={onSendText} />}
      </div>
    );
  }
  if (data?.kind !== 'decision_kit_change') return null;
  return (
    <div style={cardStyle} data-card="confirm">
      <div style={{ ...eyebrowStyle, marginBottom: 8 }}>Decision Kit change</div>
      <div style={{ fontSize: 13.5, color: C.navy, lineHeight: 1.5 }}>
        {data.from_label || 'Current kit'} → <strong>{data.to_label || 'No kit'}</strong>
      </div>
      <div style={{ fontSize: 12, color: C.ink, marginTop: 4 }}>Changing the kit re-scores this decision.</div>
      {showActions && <ActionButtons actions={data?.actions} onSendText={onSendText} />}
    </div>
  );
}

const SOURCE_LABELS = { snowflake: 'Snowflake', salesforce: 'Salesforce' };

function formatCell(value) {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'number') return value.toLocaleString('en-US', { maximumFractionDigits: 2 });
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

// Query results exactly as the connector returned them. The AI explains
// them in its reply; the numbers themselves come from here.
export function DataTableCard({ data }) {
  const columns = Array.isArray(data?.columns) ? data.columns : [];
  const rows = Array.isArray(data?.rows) ? data.rows : [];
  if (!columns.length || !rows.length) return null;
  const total = Number(data?.returned_rows) || rows.length;
  const source = SOURCE_LABELS[data?.source] || data?.source || 'Data';
  return (
    <div style={{ ...cardStyle, maxWidth: 720, padding: 0, overflow: 'hidden' }} data-card="data_table">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 10, padding: '12px 16px 8px' }}>
        <span style={eyebrowStyle}>{source} data</span>
        <span style={{ fontSize: 11.5, color: C.ink, fontFamily: 'JetBrains Mono, monospace' }}>{data?.table}</span>
      </div>
      <div style={{ overflowX: 'auto', borderTop: `1px solid ${C.line}` }}>
        <table style={{ borderCollapse: 'collapse', width: '100%', fontSize: 12.5 }}>
          <thead>
            <tr style={{ background: C.track }}>
              {columns.map((column) => (
                <th key={column} style={{ textAlign: 'left', padding: '7px 12px', color: C.navy, fontWeight: 600, whiteSpace: 'nowrap' }}>{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              // eslint-disable-next-line react/no-array-index-key
              <tr key={index} style={{ borderTop: `1px solid ${C.line}` }}>
                {columns.map((column) => {
                  const value = row?.[column];
                  const numeric = typeof value === 'number';
                  const text = formatCell(value);
                  return (
                    <td
                      key={column}
                      title={text.length > 40 ? text : undefined}
                      style={{
                        padding: '6px 12px', color: C.navy, whiteSpace: 'nowrap',
                        textAlign: numeric ? 'right' : 'left',
                        fontVariantNumeric: numeric ? 'tabular-nums' : undefined,
                        maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis',
                      }}
                    >
                      {text}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div style={{ padding: '8px 16px', fontSize: 11.5, color: C.ink, borderTop: `1px solid ${C.line}` }}>
        {total > rows.length ? `Showing ${rows.length} of ${total.toLocaleString('en-US')} rows` : `${total.toLocaleString('en-US')} row${total === 1 ? '' : 's'}`}
      </div>
    </div>
  );
}

// True when `message` holds the newest card of its type in the conversation,
// so only that card offers buttons.
export function isLatestCard(message, messages) {
  const type = message?.artifact?.type;
  if (!type || !Array.isArray(messages)) return false;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index]?.artifact?.type === type) return messages[index].artifact === message.artifact;
  }
  return false;
}
