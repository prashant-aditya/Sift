import { useMemo } from 'react'
import type { CostReport, RateCardResponse } from '../api/types.ts'
import { useApp } from '../auth/context.ts'
import { ErrorNotice } from '../components/ErrorNotice.tsx'
import { Empty, Icon, Notice, Spinner } from '../components/ui.tsx'
import { contentTypeLabel, shortEndpoint, type ServiceConfig } from '../config/services.ts'
import { formatBucket, formatCompact, formatCost, formatDateTime, formatInt, formatMs, formatPercent, plural } from '../lib/format.ts'
import { useAsync, useRoute } from '../lib/hooks.ts'
import { traceHref } from '../lib/router.ts'
import { ChartCard, Heatmap, Legend, RankedBars, StackedColumns } from './charts.tsx'
import { PRESETS, autoBucket, colorFor, isoDate, modelColors, presetRange, sessionColors, type RangePreset } from './priceData.ts'

function Kpi({ label, value, sub, hero = false, warn = false }: { label: string; value: string; sub?: string; hero?: boolean; warn?: boolean }) {
  return (
    <div className={`card kpi${hero ? ' kpi-hero' : ''}`}>
      <div className="kpi-label" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        {warn ? <Icon name="alert" className="status-icon" /> : null}
        {label}
      </div>
      <div className="kpi-value">{value}</div>
      {sub ? <div className="kpi-sub">{sub}</div> : null}
    </div>
  )
}

function price(n: number | null): string {
  return n === null ? '—' : `${n}`
}

export function RateCard({ card }: { card: RateCardResponse }) {
  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h3>Rate card</h3>
          <div className="muted" style={{ fontSize: 12.5 }}>
            USD per 1M tokens · prices checked {card.verified_on} · change them in pricing.py or LLM_PRICING_OVERRIDES
          </div>
        </div>
      </div>
      {card.unpriced_models.length ? (
        <div style={{ padding: '12px 16px 0' }}>
          <Notice tone="warn" title="Calls to models with no price (counted as $0)">
            {card.unpriced_models.map((m) => `${m.provider}/${m.model} (${plural(m.calls, 'call')})`).join(', ')}
          </Notice>
        </div>
      ) : null}
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th>Model</th>
              <th>Provider</th>
              <th className="right">Input</th>
              <th className="right">Output</th>
              <th className="right">Cached input</th>
              <th>Long context</th>
              <th>Notes</th>
            </tr>
          </thead>
          <tbody>
            {card.rows.map((r) => (
              <tr key={r.model}>
                <td className="mono">{r.model}</td>
                <td>{r.provider}</td>
                <td className="right num">{price(r.input)}</td>
                <td className="right num">{price(r.output)}</td>
                <td className="right num">{price(r.cached_input)}</td>
                <td className="muted">
                  {r.long_context_above ? `above ${formatCompact(r.long_context_above)}: ${price(r.long_input)} / ${price(r.long_output)}` : '—'}
                </td>
                <td>
                  {r.override ? <span className="chip chip-warn">override</span> : null}
                  {r.free_tier ? <span className="chip">free tier</span> : null}
                  {r.self_hosted ? <span className="chip">self-hosted</span> : null}
                  {r.upcoming.map((u) => (
                    <span key={u.effective} className="chip">
                      from {u.effective}: ${u.input} / ${u.output}
                    </span>
                  ))}
                  {r.note ? <span className="muted"> {r.note}</span> : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

export function PriceDashboard({
  svc,
  report,
  colors: given,
}: {
  svc: ServiceConfig
  report: CostReport
  /** Model colours kept across reloads; defaults to this report's models. */
  colors?: Map<string, string>
}) {
  const k = report.kpis
  const own = useMemo(() => modelColors(report.filters.models), [report.filters.models])
  const colors = given ?? own
  const series = report.timeseries.series
  const bucket = report.range.bucket
  const hasData = k.llm_calls > 0

  if (!hasData) {
    return (
      <div className="card">
        <Empty>
          {svc.text.emptyPrice} {plural(report.scanned_runs, 'run')} in range.
        </Empty>
      </div>
    )
  }

  const timeTable = (
    <table className="table">
      <thead>
        <tr>
          <th>{bucket === 'day' ? 'Day' : 'Hour'}</th>
          {series.map((s) => (
            <th key={s.model} className="right mono">
              {s.model}
            </th>
          ))}
          <th className="right">Total</th>
          <th className="right">Calls</th>
          <th className="right">Runs</th>
        </tr>
      </thead>
      <tbody>
        {report.timeseries.buckets.map((b, i) => (
          <tr key={b}>
            <td className="num">{formatBucket(b, bucket)}</td>
            {series.map((s) => (
              <td key={s.model} className="right num">
                {formatCost(s.values[i])}
              </td>
            ))}
            <td className="right num">{formatCost(series.reduce((n, s) => n + (s.values[i] || 0), 0))}</td>
            <td className="right num">{formatInt(report.timeseries.calls[i])}</td>
            <td className="right num">{formatInt(report.timeseries.runs[i])}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )

  const modelTable = (
    <table className="table">
      <thead>
        <tr>
          <th>Model</th>
          <th className="right">Calls</th>
          <th className="right">In</th>
          <th className="right">Out</th>
          <th className="right">Avg</th>
          <th className="right">p95</th>
          <th className="right">Share</th>
          <th className="right">Cost</th>
        </tr>
      </thead>
      <tbody>
        {report.by_model.map((m) => (
          <tr key={`${m.provider}/${m.model}`}>
            <td className="mono">
              {m.provider}/{m.model}
              {m.unpriced_calls ? <span className="chip chip-warn" style={{ marginLeft: 6 }}>{m.unpriced_calls} unpriced</span> : null}
            </td>
            <td className="right num">{formatInt(m.calls)}</td>
            <td className="right num">{formatCompact(m.input_tokens)}</td>
            <td className="right num">{formatCompact(m.output_tokens)}</td>
            <td className="right num">{formatMs(m.avg_ms)}</td>
            <td className="right num">{formatMs(m.p95_ms)}</td>
            <td className="right num">{formatPercent(m.share, 1)}</td>
            <td className="right num">{formatCost(m.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )

  const stepTable = (
    <table className="table">
      <thead>
        <tr>
          <th>Step</th>
          <th>Models</th>
          <th className="right">Calls</th>
          <th className="right">Avg</th>
          <th className="right">p95</th>
          <th className="right">Share</th>
          <th className="right">Cost</th>
        </tr>
      </thead>
      <tbody>
        {report.by_step.map((s) => (
          <tr key={s.step}>
            <td>{s.step}</td>
            <td className="mono">{s.models.join(', ')}</td>
            <td className="right num">{formatInt(s.calls)}</td>
            <td className="right num">{formatMs(s.avg_ms)}</td>
            <td className="right num">{formatMs(s.p95_ms)}</td>
            <td className="right num">{formatPercent(s.share, 1)}</td>
            <td className="right num">{formatCost(s.cost_usd)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )

  return (
    <div className="stack">
      <div className="kpis">
        <Kpi
          hero
          label="LLM spend"
          value={formatCost(k.cost_usd)}
          sub={`${formatDateTime(report.range.from, false)} – ${formatDateTime(report.range.to, false)}`}
        />
        <Kpi label="Runs" value={formatCompact(k.runs)} sub={`${formatInt(k.runs_with_llm)} called an LLM · ${formatInt(k.failed_runs)} failed`} />
        <Kpi label="LLM calls" value={formatCompact(k.llm_calls)} sub={k.errors ? `${formatInt(k.errors)} failed` : 'none failed'} />
        <Kpi label="Avg cost per run" value={formatCost(k.avg_cost_per_run)} />
        <Kpi label="Latency per call" value={formatMs(k.avg_ms_per_call)} sub={`p95 ${formatMs(k.p95_ms)}`} />
        <Kpi
          label="Tokens in / out"
          value={`${formatCompact(k.input_tokens)} / ${formatCompact(k.output_tokens)}`}
          sub={`${formatPercent(k.cache_ratio, 1)} of input from cache`}
        />
        {k.unpriced_calls ? <Kpi warn label="Unpriced calls" value={formatInt(k.unpriced_calls)} sub="counted as $0, see the rate card" /> : null}
      </div>

      <ChartCard
        title="Cost over time"
        subtitle={`Per ${bucket}, stacked by model${series.length > 6 ? ' (top 6, the rest as other)' : ''}`}
        table={timeTable}
      >
        <Legend items={series.map((s) => ({ label: s.model, color: colorFor(colors, s.model) }))} />
        <StackedColumns buckets={report.timeseries.buckets} series={series} colors={colors} bucket={bucket} />
      </ChartCard>

      <div className="grid-2">
        <ChartCard title="By model" subtitle="Priced by the rate-card model each call resolved to" table={modelTable}>
          <RankedBars
            items={report.by_model.map((m) => ({
              key: `${m.provider}/${m.model}`,
              label: m.model,
              value: m.cost_usd,
              color: colorFor(colors, m.model),
              title: `${m.provider}/${m.model}: ${formatCost(m.cost_usd)} · ${plural(m.calls, 'call')} · p95 ${formatMs(m.p95_ms)}`,
            }))}
          />
        </ChartCard>
        <ChartCard title="By step" subtitle="The pipeline step each call was made in" table={stepTable}>
          <RankedBars
            items={report.by_step.map((s) => ({
              key: s.step,
              label: s.step,
              value: s.cost_usd,
              title: `${s.step}: ${formatCost(s.cost_usd)} · ${plural(s.calls, 'call')} · ${s.models.join(', ')}`,
            }))}
          />
        </ChartCard>
      </div>

      <ChartCard title="Step × model" subtitle="Where the money goes, cell by cell">
        <Heatmap rows={report.matrix.steps} columns={report.matrix.models} cells={report.matrix.cells} />
      </ChartCard>

      <section className="card">
        <div className="card-head">
          <h3>By API and task</h3>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Endpoint</th>
                <th>Type</th>
                <th className="right">Runs</th>
                <th className="right">Failed</th>
                <th className="right">LLM calls</th>
                <th className="right">Avg run</th>
                <th className="right">Avg cost</th>
                <th className="right">Cost</th>
              </tr>
            </thead>
            <tbody>
              {report.by_api.map((a) => (
                <tr key={`${a.api}:${a.content_type}`}>
                  <td className="mono">{shortEndpoint(svc, a.api)}</td>
                  <td>{contentTypeLabel(svc, a.content_type)}</td>
                  <td className="right num">{formatInt(a.runs)}</td>
                  <td className="right num">{a.failed_runs ? formatInt(a.failed_runs) : '—'}</td>
                  <td className="right num">{formatInt(a.llm_calls)}</td>
                  <td className="right num">{formatMs(a.avg_duration_ms)}</td>
                  <td className="right num">{formatCost(a.avg_cost)}</td>
                  <td className="right num">{formatCost(a.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <div>
            <h3>Step configuration</h3>
            <div className="muted" style={{ fontSize: 12.5 }}>
              Every step, role, model and setting combination, and what it costs per call
            </div>
          </div>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Step · role</th>
                <th>Model</th>
                <th>Settings</th>
                <th className="right">Calls</th>
                <th className="right">Avg in</th>
                <th className="right">Avg out</th>
                <th className="right">Avg</th>
                <th className="right">p95</th>
                <th className="right">Cost</th>
              </tr>
            </thead>
            <tbody>
              {report.step_config.map((c, i) => (
                <tr key={i}>
                  <td>
                    {c.step} · {c.role ?? 'llm'}
                    {c.errors ? <span className="chip chip-error" style={{ marginLeft: 6 }}>{c.errors} failed</span> : null}
                  </td>
                  <td className="mono">
                    {c.provider}/{c.model}
                  </td>
                  <td className="muted">
                    {[
                      c.temperature !== null ? `temp ${c.temperature}` : null,
                      c.max_tokens !== null ? `max ${c.max_tokens}` : null,
                      c.effort ? `effort ${c.effort}` : null,
                    ]
                      .filter(Boolean)
                      .join(' · ') || '—'}
                  </td>
                  <td className="right num">{formatInt(c.calls)}</td>
                  <td className="right num">{formatInt(c.avg_input_tokens)}</td>
                  <td className="right num">{formatInt(c.avg_output_tokens)}</td>
                  <td className="right num">{formatMs(c.avg_ms)}</td>
                  <td className="right num">{formatMs(c.p95_ms)}</td>
                  <td className="right num">{formatCost(c.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card">
        <div className="card-head">
          <h3>Most expensive runs</h3>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Run</th>
                {svc.topRunColumns.map((c) => (
                  <th key={c.label}>{c.label}</th>
                ))}
                <th>Started</th>
                <th className="right">Took</th>
                <th className="right">Calls</th>
                <th className="right">Tokens in / out</th>
                <th className="right">Cost</th>
              </tr>
            </thead>
            <tbody>
              {report.top_runs.map((r) => (
                <tr key={r.trace_id} className="clickable" onClick={() => (window.location.hash = traceHref(svc.id, r.trace_id))}>
                  <td>
                    <a href={traceHref(svc.id, r.trace_id)} className="mono">
                      {r.trace_id.slice(0, 8)}
                    </a>{' '}
                    <span className="muted">
                      {shortEndpoint(svc, r.endpoint)} · {contentTypeLabel(svc, r.content_type)}
                    </span>
                    {r.status === 'error' ? <span className="chip chip-error" style={{ marginLeft: 6 }}>failed</span> : null}
                  </td>
                  {svc.topRunColumns.map((c) => {
                    const text = c.value(r)
                    return (
                      <td key={c.label} className="cell-clip" title={text}>
                        {text}
                      </td>
                    )
                  })}
                  <td className="num">{formatDateTime(r.started_at)}</td>
                  <td className="right num">{formatMs(r.duration_ms)}</td>
                  <td className="right num">{formatInt(r.llm_calls)}</td>
                  <td className="right num">
                    {formatCompact(r.input_tokens)} / {formatCompact(r.output_tokens)}
                  </td>
                  <td className="right num">{formatCost(r.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}

export function PricePage() {
  const { svc, client } = useApp()
  const [route, navigate] = useRoute()
  const p = route.params
  const preset: RangePreset = p.range === '24h' || p.range === '30d' || p.range === 'custom' ? p.range : '7d'
  // Presets are recomputed per load so "last 7 days" always ends now.
  const range = preset === 'custom' ? { from: p.from ?? '', to: p.to ?? '' } : presetRange(preset)
  const bucket = p.bucket === 'hour' || p.bucket === 'day' ? p.bucket : autoBucket(range.from, range.to)
  const query = {
    from: range.from || undefined,
    to: range.to || undefined,
    bucket,
    content_type: p.type,
    model: p.model,
    provider: p.provider,
  }
  const key = JSON.stringify({ preset, from: p.from, to: p.to, bucket, type: p.type, model: p.model, provider: p.provider })
  const report = useAsync(`costs:${key}`, () => client.costs(query))
  const card = useAsync(`rate:${preset}:${p.from}:${p.to}`, () => client.rateCard({ from: query.from, to: query.to }))

  const set = (patch: Record<string, string | undefined>) => {
    const params = { ...p }
    for (const [k, v] of Object.entries(patch)) {
      if (v === undefined || v === '') delete params[k]
      else params[k] = v
    }
    navigate({ ...route, params }, { replace: true })
  }
  const filters = report.data?.filters
  // Colour follows the model for the whole visit, whatever the filters do.
  const data = report.data
  const colors = useMemo(
    () => sessionColors([...(data?.filters.models ?? []), ...(data?.timeseries.series.map((s) => s.model) ?? [])]),
    [data],
  )

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Price Tracer</h1>
          <p className="muted">
            What {svc.label}'s LLM calls cost, by model, step and endpoint
            {report.data ? ` · ${plural(report.data.scanned_runs, 'run')} in range` : ''}
          </p>
        </div>
      </div>

      <div className="filters" role="group" aria-label="Filters">
        <div className="segmented" role="group" aria-label="Date range">
          {PRESETS.map((r) => (
            <button key={r.id} type="button" aria-pressed={preset === r.id} onClick={() => set({ range: r.id === '7d' ? undefined : r.id, from: undefined, to: undefined })}>
              {r.label}
            </button>
          ))}
          <button
            type="button"
            aria-pressed={preset === 'custom'}
            onClick={() => set({ range: 'custom', from: p.from ?? isoDate(Date.now() - 7 * 86_400_000), to: p.to ?? isoDate(Date.now()) })}
          >
            Custom
          </button>
        </div>
        {preset === 'custom' ? (
          <>
            <input className="input" type="date" aria-label="From" value={(p.from ?? '').slice(0, 10)} onChange={(e) => set({ from: e.target.value })} />
            <span className="muted">to</span>
            <input className="input" type="date" aria-label="To" value={(p.to ?? '').slice(0, 10)} onChange={(e) => set({ to: e.target.value })} />
          </>
        ) : null}
        <select className="select" aria-label="Bucket" value={p.bucket ?? ''} onChange={(e) => set({ bucket: e.target.value })}>
          <option value="">Auto ({bucket === 'hour' ? 'hourly' : 'daily'})</option>
          <option value="hour">Hourly</option>
          <option value="day">Daily</option>
        </select>
        <select className="select" aria-label="Content type" value={p.type ?? ''} onChange={(e) => set({ type: e.target.value })}>
          <option value="">All types</option>
          {(filters?.content_types ?? svc.contentTypes.map((c) => c.id)).map((t) => (
            <option key={t} value={t}>
              {contentTypeLabel(svc, t)}
            </option>
          ))}
        </select>
        <select className="select" aria-label="Provider" value={p.provider ?? ''} onChange={(e) => set({ provider: e.target.value })}>
          <option value="">All providers</option>
          {(filters?.providers ?? []).map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
        <select className="select" aria-label="Model" value={p.model ?? ''} onChange={(e) => set({ model: e.target.value })}>
          <option value="">All models</option>
          {(filters?.models ?? []).map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
        <button type="button" className="btn btn-ghost" onClick={() => { report.reload(); card.reload() }} aria-label="Refresh">
          {report.loading ? <Spinner /> : <Icon name="refresh" />}
        </button>
      </div>

      {report.error ? <ErrorNotice error={report.error} onRetry={report.reload} /> : null}
      {report.data ? (
        <div className={report.loading ? 'loading' : undefined}>
          <PriceDashboard svc={svc} report={report.data} colors={colors} />
        </div>
      ) : !report.error ? (
        <Empty>
          <Spinner /> Adding up costs…
        </Empty>
      ) : null}

      <div style={{ marginTop: 16 }}>
        {card.error ? <ErrorNotice error={card.error} onRetry={card.reload} /> : null}
        {card.data ? <RateCard card={card.data} /> : null}
      </div>
    </>
  )
}
