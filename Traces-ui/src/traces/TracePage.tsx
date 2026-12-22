import { useCallback, useMemo, useState } from 'react'
import { mapLimit, saveBlob } from '../api/client.ts'
import type { IndexRow, LlmUsageGroup, Trace } from '../api/types.ts'
import { useApp } from '../auth/context.ts'
import { ErrorNotice, errorText } from '../components/ErrorNotice.tsx'
import { Chip, CopyButton, Empty, Icon, Notice, Spinner, StatusBadge } from '../components/ui.tsx'
import { contentTypeLabel, shortEndpoint, type ServiceConfig } from '../config/services.ts'
import { formatCost, formatDateTime, formatInt, formatMs, plural } from '../lib/format.ts'
import { useAsync, useRoute } from '../lib/hooks.ts'
import { isTraceId, traceHref } from '../lib/router.ts'
import { ComparisonView } from './ComparePage.tsx'
import { compareTraces } from './compare.ts'
import { traceInsights, type Insight } from './insights.ts'
import { LINK_CONCURRENCY, chainLinks, graft, idsToFetch, planLinks, type LinkPlan } from './linkedTraces.ts'
import { llmCalls, totals } from './llmStats.ts'
import { SpanInspector } from './SpanInspector.tsx'
import { ancestors, flatten, parentIds, timelineEnd, type ViewSpan } from './tree.ts'
import { Waterfall, WaterfallLegend } from './Waterfall.tsx'

export type TraceTab = 'steps' | 'llm' | 'usage' | 'linked'

export interface Linked {
  plan: LinkPlan
  docs: Map<string, Trace>
  failed: number
}

function InsightList({ insights, onSelect }: { insights: Insight[]; onSelect: (spanId: string) => void }) {
  if (!insights.length) return null
  return (
    <div className="insights" aria-label="Worth knowing">
      {insights.map((i) => {
        const body = (
          <>
            <Icon name={i.level === 'info' ? 'info' : 'alert'} className="insight-icon" />
            <span>
              <span className="insight-title">{i.title}</span>
              {i.detail ? <span className="insight-detail"> · {i.detail}</span> : null}
            </span>
          </>
        )
        return i.spanId ? (
          <button key={i.id} type="button" className={`insight insight-${i.level}`} onClick={() => onSelect(i.spanId!)}>
            {body}
          </button>
        ) : (
          <div key={i.id} className={`insight insight-${i.level}`}>
            {body}
          </div>
        )
      })}
    </div>
  )
}

function LlmTable({ root, selectedId, onSelect }: { root: ViewSpan; selectedId: string | null; onSelect: (id: string) => void }) {
  const rows = llmCalls(root)
  if (!rows.length) return <Empty>No LLM calls in this run.</Empty>
  const t = totals(rows)
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Step · role</th>
            <th>Model</th>
            <th className="right">In</th>
            <th className="right">Out</th>
            <th className="right">Cached</th>
            <th className="right">Took</th>
            <th className="right">Cost</th>
            <th>Finish</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr
              key={r.span.span_id}
              className={`clickable${r.span.span_id === selectedId ? ' selected' : ''}`}
              onClick={() => onSelect(r.span.span_id)}
            >
              <td>
                {r.step} · {r.view.role ?? 'llm'}
                {r.linkedTraceId ? <span className="chip chip-task" style={{ marginLeft: 6 }}>task run</span> : null}
                {r.view.failed ? (
                  <span className="chip chip-error" style={{ marginLeft: 6 }}>
                    failed
                  </span>
                ) : null}
              </td>
              <td className="mono">{r.view.modelReported ?? r.view.model ?? '?'}</td>
              <td className="right num">{formatInt(r.view.inputTokens)}</td>
              <td className="right num">{formatInt(r.view.outputTokens)}</td>
              <td className="right num">{formatInt(r.view.cachedInputTokens)}</td>
              <td className="right num">{formatMs(r.view.elapsedMs)}</td>
              <td className="right num">{r.view.priced ? formatCost(r.view.cost ?? 0) : 'no price'}</td>
              <td>{r.view.finishReason ?? '—'}</td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <th>{plural(t.calls, 'call')}</th>
            <th />
            <th className="right num">{formatInt(t.inputTokens)}</th>
            <th className="right num">{formatInt(t.outputTokens)}</th>
            <th className="right num">{formatInt(t.cachedInputTokens)}</th>
            <th className="right num">{formatMs(t.elapsedMs)}</th>
            <th className="right num">{formatCost(t.cost)}</th>
            <th />
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

function UsageTable({ groups }: { groups: LlmUsageGroup[] }) {
  if (!groups.length) return <Empty>No LLM usage recorded.</Empty>
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Step</th>
            <th>Role</th>
            <th>Model</th>
            <th>Settings</th>
            <th className="right">Calls</th>
            <th className="right">In</th>
            <th className="right">Out</th>
            <th className="right">Slowest</th>
            <th className="right">Cost</th>
          </tr>
        </thead>
        <tbody>
          {groups.map((g, i) => (
            <tr key={i}>
              <td>{g.step}</td>
              <td>{g.role ?? '—'}</td>
              <td className="mono">
                {g.provider}/{g.model}
              </td>
              <td className="muted">
                {[
                  g.temperature !== null ? `temp ${g.temperature}` : null,
                  g.max_tokens !== null ? `max ${g.max_tokens}` : null,
                  g.effort ? `effort ${g.effort}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ') || '—'}
              </td>
              <td className="right num">
                {formatInt(g.calls)}
                {g.errors ? <span className="chip chip-error" style={{ marginLeft: 6 }}>{g.errors} failed</span> : null}
              </td>
              <td className="right num">{formatInt(g.input_tokens)}</td>
              <td className="right num">{formatInt(g.output_tokens)}</td>
              <td className="right num">{formatMs(g.max_ms)}</td>
              <td className="right num">
                {formatCost(g.cost_usd)}
                {g.unpriced_calls ? <span className="chip chip-warn" style={{ marginLeft: 6 }}>{g.unpriced_calls} unpriced</span> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function LinkedList({ svc, rows, title }: { svc: ServiceConfig; rows: IndexRow[]; title: string }) {
  if (!rows.length) return null
  return (
    <>
      <div className="section-title" style={{ padding: '0 16px' }}>
        {title}
      </div>
      <table className="table">
        <tbody>
          {rows.map((r) => (
            <tr key={r.trace_id} className="clickable" onClick={() => (window.location.hash = traceHref(svc.id, r.trace_id))}>
              <td>
                <a href={traceHref(svc.id, r.trace_id)}>{svc.rowTitle(r)}</a>
              </td>
              <td>
                <StatusBadge status={r.status} />
              </td>
              <td className="num">{formatDateTime(r.started_at)}</td>
              <td className="right num">{formatMs(r.duration_ms)}</td>
              <td className="right num">{formatCost(r.summary?.estimated_cost_usd ?? 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

export function TraceView({
  svc,
  doc,
  linked,
  linkedLoading = false,
  selectedId,
  tab,
  onSelect,
  onTab,
  onDownload,
}: {
  svc: ServiceConfig
  doc: Trace
  linked: Linked | null
  linkedLoading?: boolean
  selectedId: string | null
  tab: TraceTab
  onSelect: (spanId: string) => void
  onTab: (tab: TraceTab) => void
  onDownload?: () => void
}) {
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(new Set())
  const [showTasks, setShowTasks] = useState(true)
  const [compareWith, setCompareWith] = useState('')

  const graftMap = useMemo(() => {
    const map = new Map<string, Trace[]>()
    if (!linked || !showTasks) return map
    for (const [spanId, rows] of linked.plan.bySpan) {
      const docs = rows.map((r) => linked.docs.get(r.trace_id)).filter((d): d is Trace => Boolean(d))
      if (docs.length) map.set(spanId, docs)
    }
    return map
  }, [linked, showTasks])
  const root = useMemo(() => graft(doc.root, graftMap), [doc.root, graftMap])
  const rows = useMemo(() => flatten(root, collapsed), [root, collapsed])
  const totalMs = timelineEnd(rows)
  const insights = useMemo(() => traceInsights(doc, root), [doc, root])
  const selectedRow = rows.find((r) => r.span.span_id === selectedId) ?? rows[0]
  const path = selectedRow ? ancestors(root, selectedRow.span.span_id) : []
  const links = chainLinks(doc)
  const s = doc.summary
  const graftedCount = [...graftMap.values()].reduce((n, d) => n + d.length, 0)
  const linkedRows = linked ? [...linked.plan.bySpan.values()].flat() : []
  const otherRows = linked?.plan.others ?? []
  const llm = totals(llmCalls(doc.root))

  const toggle = useCallback((id: string) => {
    setCollapsed((c) => {
      const next = new Set(c)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])

  const select = (id: string) => {
    // Open every collapsed parent of the step being shown.
    const chain = ancestors(root, id)
    if (chain.some((p) => collapsed.has(p.span_id))) {
      setCollapsed((c) => {
        const next = new Set(c)
        for (const p of chain) next.delete(p.span_id)
        return next
      })
    }
    onSelect(id)
  }

  const tabs: { id: TraceTab; label: string }[] = [
    { id: 'steps', label: `Steps · ${doc.span_count}` },
    { id: 'llm', label: `LLM calls · ${s.llm_calls ?? 0}` },
    { id: 'usage', label: 'Cost roll-up' },
  ]
  if (linkedRows.length || otherRows.length) tabs.push({ id: 'linked', label: `Linked runs · ${linkedRows.length + otherRows.length}` })

  return (
    <>
      <div className="trace-head">
        <nav className="crumbs" aria-label="Breadcrumb">
          <a href={`#/${svc.id}/traces`}>
            <Icon name="arrow-left" /> Runs
          </a>
          <span>/</span>
          <span className="mono">{doc.trace_id.slice(0, 8)}</span>
          <CopyButton text={doc.trace_id} label="Copy id" />
        </nav>
        <div className="trace-title">
          <h1>{svc.rowTitle(doc)}</h1>
          <StatusBadge status={doc.status} label={doc.status === 'error' ? 'failed' : 'ok'} />
        </div>
        <div className="run-sub" style={{ marginTop: 0 }}>
          <span className="mono">{shortEndpoint(svc, doc.endpoint)}</span>
          <span className="chip">{contentTypeLabel(svc, doc.content_type)}</span>
          {svc.chips(doc).map((c) => (
            <Chip key={c.label} chip={c} />
          ))}
          {doc.app_env ? <span className="chip">env <b>{String(doc.app_env)}</b></span> : null}
          {links.origin ? (
            <a className="chip chip-task" href={traceHref(svc.id, links.origin)}>
              started by <b>{links.origin.slice(0, 8)}</b>
            </a>
          ) : null}
          {links.parent ? (
            <a className="chip chip-task" href={traceHref(svc.id, links.parent)}>
              queued by <b>{links.parent.slice(0, 8)}</b>
            </a>
          ) : null}
          {links.caller ? (
            <span className="chip" title={links.caller}>
              caller <b>{links.caller.slice(0, 8)}</b>
            </span>
          ) : null}
        </div>
        <div className="facts">
          <div className="fact">
            <span>Started</span>
            <b className="num">{formatDateTime(doc.started_at)}</b>
          </div>
          <div className="fact">
            <span>Took</span>
            <b className="num">{formatMs(doc.duration_ms)}</b>
          </div>
          <div className="fact">
            <span>LLM cost</span>
            <b className="num">{formatCost(s.estimated_cost_usd ?? 0)}</b>
          </div>
          <div className="fact">
            <span>LLM calls</span>
            <b className="num">
              {formatInt(s.llm_calls ?? 0)}
              {llm.elapsedMs ? <small className="muted"> · {formatMs(s.llm_ms)}</small> : null}
            </b>
          </div>
          <div className="fact">
            <span>Tokens in / out</span>
            <b className="num">
              {formatInt(s.input_tokens ?? 0)} / {formatInt(s.output_tokens ?? 0)}
            </b>
          </div>
          {svc.ioFacts(doc).map((f) => (
            <div className="fact" key={f.label}>
              <span>{f.label}</span>
              <b className="num">
                {formatInt(f.calls)}
                <small className="muted"> · {formatMs(f.ms)}</small>
              </b>
            </div>
          ))}
          {s.cached_input_tokens ? (
            <div className="fact">
              <span>Cached input</span>
              <b className="num">{formatInt(s.cached_input_tokens)}</b>
            </div>
          ) : null}
          <div className="fact" style={{ marginLeft: 'auto', flexDirection: 'row', gap: 8, alignItems: 'center' }}>
            <form
              onSubmit={(e) => {
                e.preventDefault()
                const other = compareWith.trim().toLowerCase()
                if (isTraceId(other)) window.location.hash = traceHref(svc.id, doc.trace_id, { compare: other })
              }}
              style={{ display: 'flex', gap: 6 }}
            >
              <input
                className="input mono"
                style={{ width: 170 }}
                placeholder="Compare with trace id"
                aria-label="Compare with trace id"
                value={compareWith}
                onChange={(e) => setCompareWith(e.target.value)}
              />
              <button className="btn" type="submit" disabled={!isTraceId(compareWith.trim())}>
                Compare
              </button>
            </form>
            {onDownload ? (
              <button className="btn" type="button" onClick={onDownload} title="Run folder as a zip">
                <Icon name="download" /> Zip
              </button>
            ) : null}
          </div>
        </div>
      </div>

      <InsightList insights={insights} onSelect={(id) => {
        onTab('steps')
        select(id)
      }} />

      <div className="tabs" role="tablist" style={{ marginLeft: 0, marginBottom: 12 }}>
        {tabs.map((t) => (
          <button key={t.id} type="button" role="tab" className="tab" aria-selected={tab === t.id} onClick={() => onTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'steps' ? (
        <div className="trace-layout">
          <div className="card">
            <div className="card-head">
              <WaterfallLegend />
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                {svc.taskLinking && linkedRows.length ? (
                  <label className="check" style={{ fontSize: 12.5 }}>
                    <input type="checkbox" checked={showTasks} onChange={(e) => setShowTasks(e.target.checked)} />
                    Task runs inline{graftedCount ? ` (${graftedCount})` : ''}
                  </label>
                ) : null}
                {linkedLoading ? <Spinner label="Loading linked runs" /> : null}
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setCollapsed(new Set())}>
                  Expand all
                </button>
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setCollapsed(new Set(parentIds(root)))}>
                  Collapse all
                </button>
              </div>
            </div>
            <Waterfall
              rows={rows}
              totalMs={totalMs}
              selectedId={selectedRow?.span.span_id ?? null}
              onSelect={select}
              collapsed={collapsed}
              onToggle={toggle}
            />
            {doc.dropped_spans ? (
              <div className="run-sub" style={{ padding: '8px 16px' }}>
                {plural(doc.dropped_spans, 'more step')} were not recorded (TRACE_MAX_SPANS).
              </div>
            ) : null}
          </div>
          {selectedRow ? <SpanInspector svc={svc} row={selectedRow} path={path} totalMs={totalMs} onSelect={select} /> : null}
        </div>
      ) : null}

      {tab === 'llm' ? (
        <div className="card">
          <LlmTable root={root} selectedId={selectedId} onSelect={(id) => {
            onTab('steps')
            select(id)
          }} />
        </div>
      ) : null}

      {tab === 'usage' ? (
        <div className="card">
          <div className="card-head">
            <h3>Cost by step, role, model and settings</h3>
            <span className="muted" style={{ fontSize: 12.5 }}>
              The roll-up saved with the run; it also counts steps the span limit dropped.
            </span>
          </div>
          <UsageTable groups={doc.llm_usage ?? []} />
        </div>
      ) : null}

      {tab === 'linked' ? (
        <div className="card" style={{ paddingTop: 12 }}>
          {linked?.failed ? (
            <div style={{ padding: '0 16px' }}>
              <Notice tone="warn" title={`${plural(linked.failed, 'linked run')} could not be loaded`} />
            </div>
          ) : null}
          <LinkedList svc={svc} rows={linkedRows} title="Queued by steps of this run" />
          <LinkedList svc={svc} rows={otherRows} title="Later in the same chain" />
        </div>
      ) : null}
    </>
  )
}

export function TracePage() {
  const { svc, client } = useApp()
  const [route, navigate] = useRoute()
  const traceId = route.traceId!
  const compareId = route.params.compare && isTraceId(route.params.compare) ? route.params.compare.toLowerCase() : null
  const tab: TraceTab = (['steps', 'llm', 'usage', 'linked'] as const).find((t) => t === route.params.tab) ?? 'steps'
  const [downloadError, setDownloadError] = useState<string | null>(null)

  const trace = useAsync(`trace:${traceId}`, () => client.trace(traceId))
  const other = useAsync(compareId ? `trace:${compareId}` : null, () => client.trace(compareId!))
  const doc = // The previous run stays in state while the next loads; never show it as this one.
  trace.data && trace.data.trace_id.startsWith(traceId) ? trace.data : null

  const linked = useAsync<Linked | null>(svc.taskLinking && doc && !compareId ? `linked:${doc.trace_id}` : null, async () => {
    const list = await client.list({ parent_task_id: doc!.trace_id, limit: 200 })
    const plan = planLinks(doc!, list.traces)
    const ids = idsToFetch(plan)
    const results = await mapLimit(ids, LINK_CONCURRENCY, (id) => client.trace(id))
    const docs = new Map<string, Trace>()
    let failed = 0
    results.forEach((r, i) => {
      if (r.status === 'fulfilled') docs.set(ids[i], r.value)
      else failed += 1
    })
    return { plan, docs, failed }
  })

  const setParams = (patch: Record<string, string | undefined>) => {
    const params = { ...route.params }
    for (const [k, v] of Object.entries(patch)) {
      if (v === undefined) delete params[k]
      else params[k] = v
    }
    navigate({ ...route, params }, { replace: true })
  }

  async function download() {
    setDownloadError(null)
    try {
      saveBlob(await client.download(traceId), `${svc.id}-trace-${traceId.slice(0, 8)}.zip`)
    } catch (err) {
      setDownloadError(errorText(err))
    }
  }

  if (trace.error && !doc) return <ErrorNotice error={trace.error} onRetry={trace.reload} />
  if (!doc)
    return (
      <Empty>
        <Spinner /> Loading run {traceId.slice(0, 8)}…
      </Empty>
    )

  if (compareId) {
    if (other.error) return <ErrorNotice error={other.error} onRetry={other.reload} />
    if (!other.data)
      return (
        <Empty>
          <Spinner /> Loading run {compareId.slice(0, 8)}…
        </Empty>
      )
    return (
      <ComparisonView
        svc={svc}
        comparison={compareTraces(doc, other.data)}
        onClose={() => setParams({ compare: undefined })}
        onSwap={() => navigate({ ...route, traceId: other.data!.trace_id, params: { compare: doc.trace_id } })}
      />
    )
  }

  return (
    <>
      {downloadError ? <Notice tone="error" title="Download failed">{downloadError}</Notice> : null}
      {linked.error ? <Notice tone="warn" title="Linked task runs could not be loaded">{errorText(linked.error)}</Notice> : null}
      <TraceView
        svc={svc}
        doc={doc}
        linked={linked.data}
        linkedLoading={linked.loading}
        selectedId={route.params.span ?? null}
        tab={tab}
        onSelect={(id) => setParams({ span: id })}
        onTab={(t) => setParams({ tab: t === 'steps' ? undefined : t })}
        onDownload={download}
      />
    </>
  )
}
