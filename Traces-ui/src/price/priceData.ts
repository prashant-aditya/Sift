/**
 * Price Tracer helpers: model colours, axis ticks, date presets, bucket
 * choice and heat steps. Pure functions.
 *
 * Colour follows the model, never its rank: slots are given in alphabetical
 * order of every model seen in the range (report.filters.models), so a
 * filter that hides one model does not repaint the others.
 */
import type { Bucket } from '../api/types.ts'

/** Categorical slots defined in styles.css (validated default palette). */
export const SERIES_SLOTS = 8
export const OTHER_COLOR = 'var(--series-other)'

export function seriesColor(slot: number): string {
  return `var(--series-${slot + 1})`
}

export function modelColors(allModels: string[]): Map<string, string> {
  const colors = new Map<string, string>()
  const sorted = [...new Set(allModels)].filter((m) => m !== 'other').toSorted((a, b) => a.localeCompare(b))
  sorted.forEach((model, index) => {
    colors.set(model, index < SERIES_SLOTS ? seriesColor(index) : OTHER_COLOR)
  })
  colors.set('other', OTHER_COLOR)
  return colors
}

/**
 * Keeps every colour already given and gives new models the next free
 * slots (alphabetically among the newcomers). Used across reloads, so a
 * filter that removes models never repaints the ones that stay.
 */
export function extendColors(existing: Map<string, string>, models: string[]): Map<string, string> {
  const next = new Map(existing)
  next.set('other', OTHER_COLOR)
  const used = new Set([...next.values()].filter((c) => c !== OTHER_COLOR))
  const fresh = [...new Set(models)].filter((m) => m !== 'other' && !next.has(m)).toSorted((a, b) => a.localeCompare(b))
  let slot = 0
  for (const model of fresh) {
    while (slot < SERIES_SLOTS && used.has(seriesColor(slot))) slot++
    const color = slot < SERIES_SLOTS ? seriesColor(slot) : OTHER_COLOR
    if (color !== OTHER_COLOR) used.add(color)
    next.set(model, color)
  }
  return next
}

/** Model colours for this browser tab: kept across every report loaded. */
const sessionRegistry = new Map<string, string>()

export function sessionColors(models: string[]): Map<string, string> {
  const next = extendColors(sessionRegistry, models)
  for (const [model, color] of next) sessionRegistry.set(model, color)
  return next
}

export function colorFor(colors: Map<string, string>, model: string): string {
  return colors.get(model) ?? OTHER_COLOR
}

/** Clean axis ticks from 0 to at least `max`: 1, 2 or 5 × 10^n steps. */
export function niceTicks(max: number, count = 4): number[] {
  if (!(max > 0) || !Number.isFinite(max)) return [0]
  const raw = max / count
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw) ?? 10 * power
  const ticks: number[] = []
  for (let v = 0; v < max + step * 0.999; v += step) ticks.push(Number(v.toPrecision(12)))
  return ticks
}

export type RangePreset = '24h' | '7d' | '30d' | 'custom'

export const PRESETS: { id: Exclude<RangePreset, 'custom'>; label: string; days: number }[] = [
  { id: '24h', label: 'Last 24 hours', days: 1 },
  { id: '7d', label: 'Last 7 days', days: 7 },
  { id: '30d', label: 'Last 30 days', days: 30 },
]

/** ISO date "2026-12-17" in UTC. */
export function isoDate(t: number): string {
  return new Date(t).toISOString().slice(0, 10)
}

export interface Range {
  from: string
  to: string
}

/** A preset as a from/to pair; `to` is left open (now) so new runs show up. */
export function presetRange(preset: Exclude<RangePreset, 'custom'>, now: number = Date.now()): Range {
  const days = PRESETS.find((p) => p.id === preset)?.days ?? 7
  return { from: new Date(now - days * 86_400_000).toISOString(), to: '' }
}

/** Hourly buckets for up to two days, daily beyond. */
export function autoBucket(from: string, to: string, now: number = Date.now()): Bucket {
  const start = Date.parse(from)
  const end = to ? Date.parse(to.length === 10 ? `${to}T23:59:59Z` : to) : now
  if (Number.isNaN(start) || Number.isNaN(end)) return 'day'
  return end - start <= 2 * 86_400_000 ? 'hour' : 'day'
}

/**
 * Heat levels 0..6, mapped in styles.css to one-hue (blue) ramp steps per
 * theme: light runs 100 -> 700, dark runs from near the dark surface up to
 * the light steps, so "more" is always "further from the surface".
 */
export const HEAT_LEVELS = 7

/** A heat level for value/max; null for an empty cell. Zero still gets level 0. */
export function heatLevel(value: number | null, max: number): number | null {
  if (value === null || !Number.isFinite(value)) return null
  if (!(max > 0)) return 0
  const ratio = Math.min(1, Math.max(0, value / max))
  // sqrt spreads the small values that dominate LLM costs.
  return Math.min(HEAT_LEVELS - 1, Math.floor(Math.sqrt(ratio) * HEAT_LEVELS))
}

/** Totals per bucket across series (for the axis maximum). */
export function stackTotals(series: { values: number[] }[], length: number): number[] {
  const totals = Array.from({ length }, () => 0)
  for (const s of series) s.values.forEach((v, i) => (totals[i] += v || 0))
  return totals
}
