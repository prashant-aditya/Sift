import { StatusBadge } from '../components/ui.tsx'
import type { ServiceConfig } from '../config/services.ts'
import { formatMs, formatPercent, previewValue } from '../lib/format.ts'
import { traceHref } from '../lib/router.ts'
import { LlmCallPanel, CutBadge } from './LlmCallPanel.tsx'
import { cutCharsDeep, llmCallView } from './llmPayload.ts'
import type { FlatSpan, ViewSpan } from './tree.ts'

function Value({ value }: { value: unknown }) {
  if (typeof value === 'string') return <pre className="pre">{value === '' ? '(empty)' : value}</pre>
  return <pre className="pre">{JSON.stringify(value, null, 2)}</pre>
}

export function Fields({ title, fields }: { title: string; fields?: Record<string, unknown> }) {
  const entries = Object.entries(fields ?? {})
  if (!entries.length) return null
  return (
    <>
      <div className="section-title">{title}</div>
      <div className="stack" style={{ gap: 10 }}>
        {entries.map(([key, value]) => (
          <div key={key}>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 4 }}>
              <span className="mono" style={{ fontWeight: 600 }}>
                {key}
              </span>
              <CutBadge chars={cutCharsDeep(value)} />
            </div>
            <Value value={value} />
          </div>
        ))}
      </div>
    </>
  )
}

interface Statement {
  sql: string
  ms: number
}

function statementsOf(value: unknown): Statement[] {
  if (!Array.isArray(value)) return []
  return value.filter((s): s is Statement => typeof s?.sql === 'string' && typeof s?.ms === 'number')
}

/** The SQL a step ran. The text only: values are never recorded. */
function Statements({ statements, total }: { statements: Statement[]; total: number }) {
  return (
    <>
      <div className="section-title">Database queries</div>
      <div className="stack" style={{ gap: 6 }}>
        {statements.map((s, i) => (
          <div key={i} style={{ display: 'flex', gap: 10, alignItems: 'baseline' }}>
            <span className="muted num" style={{ flex: '0 0 64px', textAlign: 'right', fontSize: 12 }}>
              {formatMs(s.ms)}
            </span>
            <code className="mono" style={{ fontSize: 12, overflowWrap: 'anywhere' }}>
              {s.sql}
            </code>
          </div>
        ))}
      </div>
      {total > statements.length ? (
        <p className="muted" style={{ margin: '6px 0 0', fontSize: 12.5 }}>
          The first {statements.length} of {total}. The count and time cover all of them.
        </p>
      ) : null}
    </>
  )
}

export function SpanInspector({
  svc,
  row,
  path,
  totalMs,
  onSelect,
}: {
  svc: ServiceConfig
  row: FlatSpan
  path: ViewSpan[]
  totalMs: number
  onSelect: (spanId: string) => void
}) {
  const span = row.span
  const view = llmCallView(span)
  const statements = statementsOf(span.attributes?.db_statements)
  const attrs = Object.entries(span.attributes ?? {}).filter(
    ([k]) => k !== 'db_statements' && (!view || k === 'unfinished'),
  )
  return (
    <div className="card inspector" aria-label="Selected step">
      <div className="card-head" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 6 }}>
        {path.length ? (
          <nav className="crumbs" aria-label="Parents" style={{ flexWrap: 'wrap', fontSize: 12.5 }}>
            {path.map((p) => (
              <span key={p.span_id} style={{ display: 'inline-flex', gap: 6 }}>
                <button type="button" className="btn btn-ghost btn-sm" style={{ padding: 0, height: 'auto' }} onClick={() => onSelect(p.span_id)}>
                  {p.name}
                </button>
                ›
              </span>
            ))}
          </nav>
        ) : null}
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, justifyContent: 'space-between' }}>
          <h2 style={{ margin: 0, fontSize: 15, fontWeight: 600, overflowWrap: 'anywhere' }}>{span.name}</h2>
          <StatusBadge status={span.status} />
        </div>
        <div className="muted num" style={{ fontSize: 12.5 }}>
          starts at {formatMs(row.offsetMs)} · took {formatMs(row.durationMs)} ({formatPercent(row.durationMs / totalMs)} of the
          view) · step {span.seq} · <span className="mono">{span.span_id}</span>
        </div>
        {span.linkedTraceId ? (
          <a className="btn btn-sm" style={{ alignSelf: 'flex-start' }} href={traceHref(svc.id, span.linkedTraceId)}>
            Open this task run
          </a>
        ) : null}
      </div>
      <div className="card-body">
        {span.error ? (
          <>
            <div className="section-title">Error</div>
            <div className="error-box">
              <b>{span.error.type}</b>
              <div style={{ marginTop: 4, overflowWrap: 'anywhere' }}>{span.error.message}</div>
            </div>
            {span.error.traceback ? (
              <details className="json" style={{ marginTop: 8 }} open={!view}>
                <summary>Traceback</summary>
                <pre className="pre tall">{span.error.traceback}</pre>
              </details>
            ) : null}
          </>
        ) : null}

        {view ? <LlmCallPanel view={view} /> : null}

        {attrs.length ? (
          <>
            <div className="section-title">Facts</div>
            <dl className="kv">
              {attrs.map(([k, v]) => (
                <div key={k} style={{ display: 'contents' }}>
                  <dt className="mono">{k}</dt>
                  <dd className="mono">{previewValue(v, 400)}</dd>
                </div>
              ))}
            </dl>
          </>
        ) : null}

        {statements.length ? (
          <Statements statements={statements} total={Number(span.attributes?.db_queries ?? statements.length)} />
        ) : null}

        {!view ? <Fields title="Inputs" fields={span.inputs} /> : null}
        {!view ? <Fields title="Outputs" fields={span.outputs} /> : null}

        {!view && !attrs.length && !span.inputs && !span.outputs && !span.error ? (
          <p className="muted" style={{ margin: 0 }}>
            Nothing recorded on this step beyond its timing.
          </p>
        ) : null}
      </div>
    </div>
  )
}
