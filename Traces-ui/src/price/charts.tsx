/**
 * Hand-written SVG charts for the Price Tracer. Marks follow the data-viz
 * spec: columns <= 24px with a 4px rounded data end and a square base, a 2px
 * surface gap between stacked segments, hairline solid grid, one tooltip
 * listing every series at the hovered position, and a table view.
 */
import { useEffect, useRef, useState, type PointerEvent, type ReactNode, type RefObject } from 'react'
import { Tooltip, type TooltipState } from '../components/ui.tsx'
import { formatBucket, formatCost, formatCostTick } from '../lib/format.ts'
import { colorFor, heatLevel, niceTicks, stackTotals } from './priceData.ts'

export function useElementWidth<T extends HTMLElement>(fallback = 640): [RefObject<T | null>, number] {
  const ref = useRef<T | null>(null)
  const [width, setWidth] = useState(fallback)
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(240, Math.floor(entry.contentRect.width))))
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return [ref, width]
}

export function ChartCard({
  title,
  subtitle,
  table,
  children,
}: {
  title: string
  subtitle?: ReactNode
  table?: ReactNode
  children: ReactNode
}) {
  const [showTable, setShowTable] = useState(false)
  return (
    <section className="card">
      <div className="card-head">
        <div>
          <h3>{title}</h3>
          {subtitle ? (
            <div className="muted" style={{ fontSize: 12.5 }}>
              {subtitle}
            </div>
          ) : null}
        </div>
        {table ? (
          <button type="button" className="btn btn-ghost btn-sm view-toggle" aria-pressed={showTable} onClick={() => setShowTable((s) => !s)}>
            {showTable ? 'Show chart' : 'Show table'}
          </button>
        ) : null}
      </div>
      <div className="card-body">{showTable && table ? <div className="table-wrap">{table}</div> : children}</div>
    </section>
  )
}

/** Rect with only the top corners rounded (data end up, square base). */
function topRoundedRect(x: number, y: number, w: number, h: number, r: number): string {
  const rr = Math.max(0, Math.min(r, w / 2, h))
  return `M${x},${y + h}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + h}Z`
}

export interface Series {
  model: string
  values: number[]
}

export function StackedColumns({
  buckets,
  series,
  colors,
  bucket,
  height = 240,
  format = formatCost,
  tickFormat = formatCostTick,
}: {
  buckets: string[]
  series: Series[]
  colors: Map<string, string>
  bucket: 'hour' | 'day'
  height?: number
  format?: (n: number) => string
  tickFormat?: (n: number) => string
}) {
  const [ref, width] = useElementWidth<HTMLDivElement>()
  const [hover, setHover] = useState<number | null>(null)
  const [tip, setTip] = useState<TooltipState | null>(null)
  const totals = stackTotals(series, buckets.length)
  const max = Math.max(0, ...totals)
  const ticks = niceTicks(max || 1, 4)
  const top = ticks[ticks.length - 1] || 1
  const pad = { left: 56, right: 8, top: 8, bottom: 26 }
  const plotW = Math.max(10, width - pad.left - pad.right)
  const plotH = height - pad.top - pad.bottom
  const band = plotW / Math.max(1, buckets.length)
  const colW = Math.max(2, Math.min(24, band * 0.7))
  const y = (v: number) => pad.top + plotH - (v / top) * plotH
  const labelEvery = Math.max(1, Math.ceil(buckets.length / Math.max(2, Math.floor(plotW / 70))))

  function onMove(event: PointerEvent<SVGRectElement>) {
    const box = (event.currentTarget.ownerSVGElement as SVGSVGElement).getBoundingClientRect()
    const index = Math.max(0, Math.min(buckets.length - 1, Math.floor((event.clientX - box.left - pad.left) / band)))
    setHover(index)
    setTip({
      x: event.clientX,
      y: event.clientY,
      title: `${formatBucket(buckets[index], bucket)} · ${format(totals[index])}`,
      rows: series
        .filter((s) => (s.values[index] ?? 0) > 0)
        .toSorted((a, b) => b.values[index] - a.values[index])
        .map((s) => ({ color: colorFor(colors, s.model), value: format(s.values[index]), label: s.model })),
    })
  }

  return (
    <div className="chart" ref={ref}>
      <svg width={width} height={height} role="img" aria-label="LLM cost over time, stacked by model">
        {ticks.map((t) => (
          <g key={t}>
            <line className={t === 0 ? 'baseline' : 'grid'} x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} />
            <text x={pad.left - 8} y={y(t)} dy="0.32em" textAnchor="end">
              {tickFormat(t)}
            </text>
          </g>
        ))}
        {buckets.map((b, i) => {
          const cx = pad.left + band * i + band / 2
          let acc = 0
          const parts = series
            .map((s) => ({ s, v: s.values[i] || 0 }))
            .filter((p) => p.v > 0)
          return (
            <g key={b} opacity={hover === null || hover === i ? 1 : 0.55}>
              {parts.map((p, k) => {
                const y0 = y(acc)
                acc += p.v
                const y1 = y(acc)
                // 2px surface gap between stacked segments.
                const gap = k > 0 ? 2 : 0
                const h = Math.max(1, y0 - y1 - gap)
                const isTop = k === parts.length - 1
                const x = cx - colW / 2
                const yTop = y0 - gap - h
                return isTop ? (
                  <path key={p.s.model} d={topRoundedRect(x, yTop, colW, h, 4)} fill={colorFor(colors, p.s.model)} />
                ) : (
                  <rect key={p.s.model} x={x} y={yTop} width={colW} height={h} fill={colorFor(colors, p.s.model)} />
                )
              })}
              {i % labelEvery === 0 ? (
                <text x={cx} y={height - 8} textAnchor="middle">
                  {formatBucket(b, bucket)}
                </text>
              ) : null}
            </g>
          )
        })}
        {hover !== null ? (
          <line className="crosshair" x1={pad.left + band * hover + band / 2} x2={pad.left + band * hover + band / 2} y1={pad.top} y2={pad.top + plotH} />
        ) : null}
        <rect
          className="hit"
          x={pad.left}
          y={pad.top}
          width={plotW}
          height={plotH}
          onPointerMove={onMove}
          onPointerLeave={() => {
            setHover(null)
            setTip(null)
          }}
        />
      </svg>
      <Tooltip state={tip} />
    </div>
  )
}

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  if (items.length < 2) return null
  return (
    <div className="legend" aria-label="Legend">
      {items.map((i) => (
        <span key={i.label}>
          <span className="swatch" style={{ background: i.color }} />
          {i.label}
        </span>
      ))}
    </div>
  )
}

export interface BarItem {
  key: string
  label: string
  value: number
  color?: string
  title?: string
}

/** Ranked horizontal bars, largest first, one number at the tip. */
export function RankedBars({ items, format = formatCost, limit = 10 }: { items: BarItem[]; format?: (n: number) => string; limit?: number }) {
  const shown = items.toSorted((a, b) => b.value - a.value).slice(0, limit)
  const max = Math.max(0, ...shown.map((i) => i.value))
  if (!shown.length) return <p className="muted">Nothing to show.</p>
  return (
    <div className="bars">
      {shown.map((item) => (
        <div className="bar-row" key={item.key} title={item.title ?? `${item.label}: ${format(item.value)}`}>
          <span className="bar-label">
            {item.color ? <span className="swatch" style={{ background: item.color }} /> : null}
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{item.label}</span>
          </span>
          <span className="bar-track">
            <span className="bar-fill" style={{ width: `${max > 0 ? (item.value / max) * 100 : 0}%`, background: item.color }} />
          </span>
          <span className="bar-value">{format(item.value)}</span>
        </div>
      ))}
      {items.length > shown.length ? <p className="faint" style={{ margin: 0, fontSize: 12.5 }}>+{items.length - shown.length} more in the table</p> : null}
    </div>
  )
}

/** Step x model cost grid; one hue, more is further from the surface. */
export function Heatmap({
  rows,
  columns,
  cells,
  format = formatCost,
}: {
  rows: string[]
  columns: string[]
  cells: (number | null)[][]
  format?: (n: number) => string
}) {
  const max = Math.max(0, ...cells.flat().map((v) => v ?? 0))
  if (!rows.length || !columns.length) return <p className="muted">Nothing to show.</p>
  return (
    <div className="table-wrap">
      <table className="heat">
        <thead>
          <tr>
            <th>Step</th>
            {columns.map((c) => (
              <th key={c} className="mono">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r}>
              <th>{r}</th>
              {columns.map((c, j) => {
                const v = cells[i]?.[j] ?? null
                const level = heatLevel(v, max)
                return level === null ? (
                  <td key={c} className="empty" title={`${r} · ${c}: no calls`}>
                    —
                  </td>
                ) : (
                  <td
                    key={c}
                    title={`${r} · ${c}: ${format(v ?? 0)}`}
                    style={{ background: `var(--heat-${level})`, color: `var(--heat-ink-${level})` }}
                  >
                    {format(v ?? 0)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="legend" style={{ marginTop: 10, alignItems: 'center' }} aria-label="Scale">
        <span>Less</span>
        {Array.from({ length: 7 }, (_, l) => (
          <span key={l} className="swatch" style={{ background: `var(--heat-${l})`, width: 18 }} />
        ))}
        <span>More ({format(max)})</span>
      </div>
    </div>
  )
}
