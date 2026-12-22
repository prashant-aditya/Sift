/** Number, time and money formatting shared by every screen. */

const intFmt = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })

export function isNum(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

/** USD with precision that suits LLM costs: $0, $0.00043, $0.012, $1.24, $1,234. */
export function formatCost(value: unknown): string {
  if (!isNum(value)) return '—'
  if (value === 0) return '$0'
  const abs = Math.abs(value)
  const sign = value < 0 ? '-' : ''
  if (abs >= 1000) return `${sign}$${intFmt.format(abs)}`
  if (abs >= 1) return `${sign}$${abs.toFixed(2)}`
  if (abs >= 0.01) return `${sign}$${abs.toFixed(3)}`
  // Two significant digits for sub-cent amounts.
  const digits = Math.min(8, Math.max(2, 1 - Math.floor(Math.log10(abs))))
  return `${sign}$${abs.toFixed(digits).replace(/0+$/, '')}`
}

/** Axis ticks: $0.04 rather than $0.040; tiny values keep formatCost's two significant digits. */
export function formatCostTick(value: unknown): string {
  if (!isNum(value)) return ''
  if (value === 0) return '$0'
  const abs = Math.abs(value)
  if (abs >= 0.01 && abs < 1000) return `${value < 0 ? '-' : ''}$${Number(abs.toFixed(3))}`
  return formatCost(value)
}

/** 850 ms · 1.2 s · 2m 05s. */
export function formatMs(value: unknown): string {
  if (!isNum(value)) return '—'
  if (value < 1000) return `${Math.round(value)} ms`
  if (value < 60_000) return `${(value / 1000).toFixed(value < 10_000 ? 2 : 1)} s`
  const minutes = Math.floor(value / 60_000)
  const seconds = Math.round((value % 60_000) / 1000)
  return `${minutes}m ${String(seconds).padStart(2, '0')}s`
}

/** Axis ticks: round values without padding zeros, so 2 s and 2.5 s, not 2.00 s. */
export function formatMsTick(value: unknown): string {
  if (!isNum(value)) return ''
  if (value === 0) return '0'
  if (value < 1000) return `${Math.round(value)} ms`
  if (value < 60_000) return `${Number((value / 1000).toFixed(2))} s`
  const minutes = Math.floor(value / 60_000)
  const seconds = Math.round((value % 60_000) / 1000)
  return seconds ? `${minutes}m ${seconds}s` : `${minutes}m`
}

/** 1,284 below 10K; 12.9K · 4.2M above. */
export function formatCompact(value: unknown): string {
  if (!isNum(value)) return '—'
  const abs = Math.abs(value)
  if (abs < 10_000) return intFmt.format(value)
  if (abs < 1_000_000) return `${(value / 1000).toFixed(abs < 100_000 ? 1 : 0)}K`
  return `${(value / 1_000_000).toFixed(1)}M`
}

export function formatInt(value: unknown): string {
  return isNum(value) ? intFmt.format(value) : '—'
}

export function formatPercent(ratio: unknown, digits = 0): string {
  if (!isNum(ratio)) return '—'
  return `${(ratio * 100).toFixed(digits)}%`
}

export function parseTime(iso: unknown): number | null {
  if (typeof iso !== 'string' || !iso) return null
  const t = Date.parse(iso)
  return Number.isNaN(t) ? null : t
}

/** "Dec 17, 15:14:23" in the viewer's time zone. */
export function formatDateTime(iso: unknown, withSeconds = true): string {
  const t = parseTime(iso)
  if (t === null) return '—'
  return new Date(t).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: withSeconds ? '2-digit' : undefined,
    hour12: false,
  })
}

/** "just now", "5 min ago", "3 h ago", "2 d ago". */
export function relativeTime(iso: unknown, now: number = Date.now()): string {
  const t = parseTime(iso)
  if (t === null) return '—'
  const s = Math.round((now - t) / 1000)
  if (s < 45) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86_400) return `${Math.round(s / 3600)} h ago`
  return `${Math.round(s / 86_400)} d ago`
}

/** Bucket label for the cost-over-time axis. */
export function formatBucket(iso: string, bucket: 'hour' | 'day'): string {
  const t = parseTime(iso)
  if (t === null) return iso
  const d = new Date(t)
  return bucket === 'day'
    ? d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
    : d.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', hour12: false })
}

/** Short text for any captured value: strings as is, the rest as JSON. */
export function previewValue(value: unknown, max = 120): string {
  let text: string
  if (typeof value === 'string') text = value
  else if (value === undefined) text = ''
  else {
    try {
      text = JSON.stringify(value)
    } catch {
      text = String(value)
    }
  }
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${formatInt(n)} ${n === 1 ? one : many}`
}
