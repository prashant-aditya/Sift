import { useEffect, useRef, type KeyboardEvent } from 'react'
import { Icon } from '../components/ui.tsx'
import { formatMs, formatMsTick } from '../lib/format.ts'
import { niceTicks } from '../price/priceData.ts'
import { isLlmCall, llmCallView } from './llmPayload.ts'
import type { FlatSpan } from './tree.ts'

function barClass(row: FlatSpan): string {
  if (row.span.status === 'error') return 'wf-bar error'
  if (row.span.status === 'skipped') return 'wf-bar skipped'
  if (isLlmCall(row.span)) return 'wf-bar llm'
  if (row.linkedTraceId) return 'wf-bar task'
  return 'wf-bar'
}

function rowLabel(row: FlatSpan): string {
  if (row.span.linkedTraceId) return row.span.name
  if (isLlmCall(row.span)) {
    const view = llmCallView(row.span)
    const what = [view?.role, view?.modelReported ?? view?.model].filter(Boolean).join(' · ')
    return what ? `llm_call · ${what}` : 'llm_call'
  }
  return row.span.name
}

export function WaterfallLegend() {
  return (
    <div className="wf-legend" aria-label="Legend">
      <span>
        <span className="swatch" style={{ background: 'var(--bar-step)' }} /> Step
      </span>
      <span>
        <span className="swatch" style={{ background: 'var(--bar-llm)' }} /> LLM call
      </span>
      <span>
        <span className="swatch" style={{ background: 'var(--bar-task)' }} /> Queued task run
      </span>
      <span>
        <span className="swatch" style={{ background: 'var(--bar-error)' }} /> Failed
      </span>
    </div>
  )
}

export function Waterfall({
  rows,
  totalMs,
  selectedId,
  onSelect,
  collapsed,
  onToggle,
}: {
  rows: FlatSpan[]
  totalMs: number
  selectedId: string | null
  onSelect: (spanId: string) => void
  collapsed: ReadonlySet<string>
  onToggle: (spanId: string) => void
}) {
  const ticks = niceTicks(totalMs, 4).filter((t) => t <= totalMs * 1.0001)
  const scale = (ms: number) => `${Math.min(100, (ms / totalMs) * 100)}%`
  const selectedRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (selectedId) selectedRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [selectedId])

  function onKey(event: KeyboardEvent<HTMLDivElement>, index: number) {
    const row = rows[index]
    const move = (to: number) => {
      const next = rows[Math.max(0, Math.min(rows.length - 1, to))]
      if (next) onSelect(next.span.span_id)
      event.preventDefault()
    }
    if (event.key === 'ArrowDown') move(index + 1)
    else if (event.key === 'ArrowUp') move(index - 1)
    else if (event.key === 'ArrowLeft' && row.hasChildren && !collapsed.has(row.span.span_id)) {
      onToggle(row.span.span_id)
      event.preventDefault()
    } else if (event.key === 'ArrowRight' && row.hasChildren && collapsed.has(row.span.span_id)) {
      onToggle(row.span.span_id)
      event.preventDefault()
    } else if (event.key === 'Enter' || event.key === ' ') {
      onSelect(row.span.span_id)
      event.preventDefault()
    }
  }

  return (
    <div className="wf" role="tree" aria-label="Steps of this run">
      <div className="wf-axis" aria-hidden="true">
        <span style={{ paddingLeft: 4 }}>Step</span>
        <div className="wf-ticks">
          {ticks.map((t) => (
            <span key={t} className="wf-tick" style={{ left: scale(t) }}>
              {formatMsTick(t)}
            </span>
          ))}
        </div>
        <span style={{ textAlign: 'right', paddingRight: 10 }}>Took</span>
      </div>
      {rows.map((row, index) => {
        const id = row.span.span_id
        const selected = id === selectedId
        const open = !collapsed.has(id)
        const left = scale(row.offsetMs)
        const width = `max(2px, ${scale(row.durationMs)})`
        return (
          <div
            key={`${row.linkedTraceId ?? ''}:${id}`}
            ref={selected ? selectedRef : undefined}
            className={`wf-row${selected ? ' selected' : ''}`}
            role="treeitem"
            aria-selected={selected}
            aria-expanded={row.hasChildren ? open : undefined}
            aria-level={row.depth + 1}
            tabIndex={selected || (!selectedId && index === 0) ? 0 : -1}
            onClick={() => onSelect(id)}
            onKeyDown={(e) => onKey(e, index)}
            title={`${row.span.name} · starts at ${formatMs(row.offsetMs)} · took ${formatMs(row.durationMs)}`}
          >
            <div className="wf-name" style={{ paddingLeft: row.depth * 14 }}>
              {row.hasChildren ? (
                <button
                  type="button"
                  className="wf-toggle"
                  aria-expanded={open}
                  aria-label={open ? `Collapse ${row.span.name}` : `Expand ${row.span.name}`}
                  tabIndex={-1}
                  onClick={(e) => {
                    e.stopPropagation()
                    onToggle(id)
                  }}
                >
                  <Icon name="chevron" />
                </button>
              ) : (
                <span className="wf-spacer" />
              )}
              {row.span.status === 'error' ? (
                <Icon name="alert" className="status-icon" title="failed" />
              ) : null}
              <span className="label">{rowLabel(row)}</span>
              {row.span.linkedTraceId ? <span className="chip chip-task">task run</span> : null}
              {row.span.status === 'skipped' ? <span className="chip">skipped</span> : null}
            </div>
            <div className="wf-track">
              {ticks.slice(1).map((t) => (
                <span key={t} className="wf-gridline" style={{ left: scale(t) }} />
              ))}
              <span className={barClass(row)} style={{ left, width }} />
            </div>
            <div className="wf-dur">{formatMs(row.durationMs)}</div>
          </div>
        )
      })}
    </div>
  )
}
