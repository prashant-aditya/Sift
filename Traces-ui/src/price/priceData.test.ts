import { describe, expect, it } from 'vitest'
import {
  HEAT_LEVELS,
  OTHER_COLOR,
  autoBucket,
  extendColors,
  heatLevel,
  modelColors,
  niceTicks,
  presetRange,
  seriesColor,
  stackTotals,
} from './priceData.ts'

describe('model colours', () => {
  it('follows the model, alphabetically, not its rank', () => {
    const colors = modelColors(['gemini-2.5-pro', 'gemini-2.5-flash', 'other'])
    expect(colors.get('gemini-2.5-flash')).toBe(seriesColor(0))
    expect(colors.get('gemini-2.5-pro')).toBe(seriesColor(1))
    expect(colors.get('other')).toBe(OTHER_COLOR)
  })

  it('folds a ninth model into the neutral colour', () => {
    const many = Array.from({ length: 9 }, (_, i) => `m${i}`)
    expect(modelColors(many).get('m8')).toBe(OTHER_COLOR)
  })

  it('never repaints a model when a filter removes others', () => {
    const first = extendColors(new Map(), ['b', 'a', 'c'])
    const after = extendColors(first, ['c', 'd'])
    expect(after.get('a')).toBe(first.get('a'))
    expect(after.get('c')).toBe(first.get('c'))
    expect(after.get('d')).toBe(seriesColor(3))
  })
})

describe('axis and buckets', () => {
  it('makes clean ticks that cover the max', () => {
    expect(niceTicks(0.0043)).toEqual([0, 0.002, 0.004, 0.006])
    expect(niceTicks(9)).toEqual([0, 2.5, 5, 7.5, 10])
    expect(niceTicks(0)).toEqual([0])
    const t = niceTicks(1234)
    expect(t[t.length - 1]).toBeGreaterThanOrEqual(1234)
  })

  it('picks hourly buckets for short ranges', () => {
    const now = Date.parse('2026-12-17T12:00:00Z')
    expect(autoBucket(presetRange('24h', now).from, '', now)).toBe('hour')
    expect(autoBucket(presetRange('7d', now).from, '', now)).toBe('day')
    expect(autoBucket('2026-12-10', '2026-12-11', now)).toBe('hour')
    expect(autoBucket('bad', '', now)).toBe('day')
  })

  it('stacks totals per bucket', () => {
    expect(stackTotals([{ values: [1, 2] }, { values: [3, 0] }], 2)).toEqual([4, 2])
  })
})

describe('heat levels', () => {
  it('maps zero to the first level, max to the last, empty to null', () => {
    expect(heatLevel(null, 10)).toBeNull()
    expect(heatLevel(0, 10)).toBe(0)
    expect(heatLevel(10, 10)).toBe(HEAT_LEVELS - 1)
    expect(heatLevel(5, 0)).toBe(0)
  })

  it('spreads small values (sqrt)', () => {
    expect(heatLevel(1, 100)).toBe(0)
    expect(heatLevel(25, 100)).toBe(3)
  })
})
