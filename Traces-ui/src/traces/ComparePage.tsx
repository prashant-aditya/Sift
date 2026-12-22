import { useState } from 'react'
import { Icon, StatusBadge } from '../components/ui.tsx'
import type { ServiceConfig } from '../config/services.ts'
import { formatCost, formatDateTime, formatInt, formatMs } from '../lib/format.ts'
import { traceHref } from '../lib/router.ts'
import { signedDelta, type LlmDiff, type TraceComparison } from './compare.ts'

function Delta({ value, format, goodWhenLower = true }: { value: number | null; format: (n: number) => string; goodWhenLower?: boolean }) {
  if (value === null || value === 0) return <span className="faint">{value === 0 ? 'same' : ''}</span>
  const better = goodWhenLower ? value < 0 : value > 0
  return (
    <span className="num" style={{ color: better ? 'var(--good-text)' : 'var(--critical-text)' }}>
      {signedDelta(value, format)}
    </span>
  )
}

function LlmRow({ diff, svc, aId, bId }: { diff: LlmDiff; svc: ServiceConfig; aId: string; bId: string }) {
  const [open, setOpen] = useState(false)
  const changed = [diff.modelChanged && 'model', diff.promptChanged && 'prompt', diff.answerChanged && 'answer'].filter(Boolean)
  const costDelta = diff.a && diff.b ? (diff.b.cost ?? 0) - (diff.a.cost ?? 0) : null
  return (
    <>
      <tr className="clickable" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <td>
          {diff.step} · {diff.role}
        </td>
        <td className="mono">{diff.a?.model ?? '—'}</td>
        <td className="mono">{diff.b?.model ?? '—'}</td>
        <td className="right num">
          {diff.a ? `${formatInt(diff.a.inputTokens)} / ${formatInt(diff.a.outputTokens)}` : '—'}
        </td>
        <td className="right num">
          {diff.b ? `${formatInt(diff.b.inputTokens)} / ${formatInt(diff.b.outputTokens)}` : '—'}
        </td>
        <td className="right num">{diff.a ? formatCost(diff.a.cost ?? 0) : '—'}</td>
        <td className="right num">{diff.b ? formatCost(diff.b.cost ?? 0) : '—'}</td>
        <td className="right">
          <Delta value={costDelta} format={formatCost} />
        </td>
        <td>
          {!diff.a ? <span className="chip">only in B</span> : !diff.b ? <span className="chip">only in A</span> : null}
          {changed.length ? <span className="chip chip-warn">{changed.join(', ')} changed</span> : diff.a && diff.b ? <span className="faint">same</span> : null}
        </td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={9} style={{ background: 'var(--surface-2)' }}>
            <div className="grid-2">
              {(['a', 'b'] as const).map((k) => {
                const side = diff[k]
                return (
                  <div key={k}>
                    <div className="section-title" style={{ marginTop: 0 }}>
                      {k.toUpperCase()}{' '}
                      {side ? (
                        <a href={traceHref(svc.id, k === 'a' ? aId : bId, { span: side.spanId })} style={{ textTransform: 'none' }}>
                          open step
                        </a>
                      ) : null}
                    </div>
                    {side ? (
                      <>
                        <div className="faint" style={{ fontSize: 12 }}>
                          Prompt
                        </div>
                        <pre className="pre">{side.prompt || '(not captured)'}</pre>
                        <div className="faint" style={{ fontSize: 12, marginTop: 8 }}>
                          Answer · {formatMs(side.elapsedMs)}
                        </div>
                        <pre className="pre">{side.answer ?? '(none)'}</pre>
                      </>
                    ) : (
                      <p className="muted">This call did not happen in {k.toUpperCase()}.</p>
                    )}
                  </div>
                )
              })}
            </div>
          </td>
        </tr>
      ) : null}
    </>
  )
}

export function ComparisonView({
  svc,
  comparison,
  onClose,
  onSwap,
}: {
  svc: ServiceConfig
  comparison: TraceComparison
  onClose: () => void
  onSwap: () => void
}) {
  const { a, b, totals } = comparison
  const [onlyDiff, setOnlyDiff] = useState(false)
  const steps = onlyDiff
    ? comparison.steps.filter((s) => !s.a || !s.b || s.a.status !== s.b.status || (s.deltaMs !== null && Math.abs(s.deltaMs) >= 50))
    : comparison.steps
  const rows: { label: string; a: string; b: string; delta: number | null; format: (n: number) => string }[] = [
    {
      label: 'Took',
      a: formatMs(totals.durationMs[0]),
      b: formatMs(totals.durationMs[1]),
      delta: totals.durationMs[0] !== null && totals.durationMs[1] !== null ? totals.durationMs[1] - totals.durationMs[0] : null,
      format: formatMs,
    },
    { label: 'LLM cost', a: formatCost(totals.cost[0]), b: formatCost(totals.cost[1]), delta: totals.cost[1] - totals.cost[0], format: formatCost },
    {
      label: 'LLM calls',
      a: formatInt(totals.llm[0].calls),
      b: formatInt(totals.llm[1].calls),
      delta: totals.llm[1].calls - totals.llm[0].calls,
      format: formatInt,
    },
    {
      label: 'Input tokens',
      a: formatInt(totals.llm[0].inputTokens),
      b: formatInt(totals.llm[1].inputTokens),
      delta: totals.llm[1].inputTokens - totals.llm[0].inputTokens,
      format: formatInt,
    },
    {
      label: 'Output tokens',
      a: formatInt(totals.llm[0].outputTokens),
      b: formatInt(totals.llm[1].outputTokens),
      delta: totals.llm[1].outputTokens - totals.llm[0].outputTokens,
      format: formatInt,
    },
    { label: 'Steps', a: formatInt(totals.spans[0]), b: formatInt(totals.spans[1]), delta: totals.spans[1] - totals.spans[0], format: formatInt },
  ]

  return (
    <>
      <div className="trace-head">
        <nav className="crumbs" aria-label="Breadcrumb">
          <a href={`#/${svc.id}/traces`}>
            <Icon name="arrow-left" /> Runs
          </a>
          <span>/</span>
          <span>Compare</span>
        </nav>
        <div className="page-head" style={{ marginBottom: 0 }}>
          <h1 style={{ margin: 0, fontSize: 19 }}>Compare two runs</h1>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="btn" onClick={onSwap}>
              Swap A and B
            </button>
            <button type="button" className="btn" onClick={onClose}>
              Back to A
            </button>
          </div>
        </div>
      </div>

      <div className="grid-2" style={{ marginBottom: 16 }}>
        {([a, b] as const).map((t, i) => (
          <div className="card card-body" key={t.trace_id}>
            <div className="faint" style={{ fontSize: 12, fontWeight: 600 }}>
              {i === 0 ? 'A' : 'B'}
            </div>
            <a href={traceHref(svc.id, t.trace_id)} style={{ fontWeight: 600, textDecoration: 'none' }}>
              {svc.rowTitle(t)}
            </a>
            <div className="run-sub">
              <StatusBadge status={t.status} />
              <span className="mono">{t.trace_id.slice(0, 8)}</span>
              <span>{formatDateTime(t.started_at)}</span>
            </div>
          </div>
        ))}
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <table className="table">
          <thead>
            <tr>
              <th />
              <th className="right">A</th>
              <th className="right">B</th>
              <th className="right">B − A</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.label}>
                <td>{r.label}</td>
                <td className="right num">{r.a}</td>
                <td className="right num">{r.b}</td>
                <td className="right">
                  <Delta value={r.delta} format={r.format} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <h3>LLM calls</h3>
          <span className="muted" style={{ fontSize: 12.5 }}>
            Matched by step, role and order · click a row for both prompts and answers
          </span>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Step · role</th>
                <th>Model A</th>
                <th>Model B</th>
                <th className="right">Tokens A</th>
                <th className="right">Tokens B</th>
                <th className="right">Cost A</th>
                <th className="right">Cost B</th>
                <th className="right">B − A</th>
                <th>Changes</th>
              </tr>
            </thead>
            <tbody>
              {comparison.llm.length ? (
                comparison.llm.map((d) => <LlmRow key={d.key} diff={d} svc={svc} aId={a.trace_id} bId={b.trace_id} />)
              ) : (
                <tr>
                  <td colSpan={9} className="muted">
                    Neither run called an LLM.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="card-head">
          <h3>Steps</h3>
          <label className="check" style={{ fontSize: 12.5 }}>
            <input type="checkbox" checked={onlyDiff} onChange={(e) => setOnlyDiff(e.target.checked)} />
            Only differences (missing, status, ≥ 50 ms)
          </label>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>Step</th>
                <th className="right">A</th>
                <th className="right">B</th>
                <th className="right">B − A</th>
              </tr>
            </thead>
            <tbody>
              {steps.map((s) => (
                <tr key={s.key}>
                  <td style={{ paddingLeft: 12 + s.depth * 14 }}>
                    {s.name}
                    {s.a?.status === 'error' || s.b?.status === 'error' ? (
                      <span className="chip chip-error" style={{ marginLeft: 6 }}>
                        failed in {s.a?.status === 'error' && s.b?.status === 'error' ? 'both' : s.a?.status === 'error' ? 'A' : 'B'}
                      </span>
                    ) : null}
                  </td>
                  <td className="right num">{s.a ? formatMs(s.a.durationMs) : <span className="faint">not run</span>}</td>
                  <td className="right num">{s.b ? formatMs(s.b.durationMs) : <span className="faint">not run</span>}</td>
                  <td className="right">
                    <Delta value={s.deltaMs} format={formatMs} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
