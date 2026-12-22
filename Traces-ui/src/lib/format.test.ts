import { describe, expect, it } from 'vitest'
import {
  formatCompact,
  formatCost,
  formatCostTick,
  formatMs,
  formatMsTick,
  formatPercent,
  plural,
  previewValue,
  relativeTime,
} from './format.ts'

describe('format', () => {
  it('formats LLM-sized costs', () => {
    expect(formatCost(0)).toBe('$0')
    expect(formatCost(0.000431)).toBe('$0.00043')
    expect(formatCost(0.0000606)).toBe('$0.000061')
    expect(formatCost(0.0123)).toBe('$0.012')
    expect(formatCost(1.236)).toBe('$1.24')
    expect(formatCost(191.71)).toBe('$191.71')
    expect(formatCost(12345)).toBe('$12,345')
    expect(formatCost(null)).toBe('—')
  })

  it('formats durations', () => {
    expect(formatMs(850)).toBe('850 ms')
    expect(formatMs(1234)).toBe('1.23 s')
    expect(formatMs(13683)).toBe('13.7 s')
    expect(formatMs(125_000)).toBe('2m 05s')
    expect(formatMs(undefined)).toBe('—')
  })

  it('formats axis ticks without padding zeros', () => {
    expect(formatMsTick(0)).toBe('0')
    expect(formatMsTick(500)).toBe('500 ms')
    expect(formatMsTick(2000)).toBe('2 s')
    expect(formatMsTick(2500)).toBe('2.5 s')
    expect(formatMsTick(120_000)).toBe('2m')
    expect(formatMsTick(90_000)).toBe('1m 30s')
    expect(formatCostTick(0)).toBe('$0')
    expect(formatCostTick(0.04)).toBe('$0.04')
    expect(formatCostTick(0.025)).toBe('$0.025')
    expect(formatCostTick(0.002)).toBe('$0.002')
    expect(formatCostTick(1.5)).toBe('$1.5')
  })

  it('compacts big numbers only past 10K', () => {
    expect(formatCompact(1284)).toBe('1,284')
    expect(formatCompact(12_900)).toBe('12.9K')
    expect(formatCompact(4_200_000)).toBe('4.2M')
  })

  it('formats the rest', () => {
    expect(formatPercent(0.0196, 1)).toBe('2.0%')
    expect(plural(1, 'run')).toBe('1 run')
    expect(plural(3, 'run')).toBe('3 runs')
    expect(previewValue({ a: 1 })).toBe('{"a":1}')
    expect(previewValue('x'.repeat(200), 10)).toHaveLength(10)
    const now = Date.parse('2026-12-17T12:00:00Z')
    expect(relativeTime('2026-12-17T11:59:50Z', now)).toBe('just now')
    expect(relativeTime('2026-12-17T11:00:00Z', now)).toBe('1 h ago')
    expect(relativeTime('nope', now)).toBe('—')
  })
})
