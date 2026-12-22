import { beforeEach, describe, expect, it } from 'vitest'
import { llmSpan, resetIds, span } from '../test/builders.ts'
import { groupBy, lastAnswer, llmCalls, totals } from './llmStats.ts'

beforeEach(resetIds)

function root() {
  return span('root', {
    children: [
      span('decompose_query', { children: [llmSpan({ role: 'decompose', cost: 0.0001, input: 120, output: 12, answer: '["q"]' })] }),
      span('synthesize', {
        children: [
          llmSpan({ role: 'synthesis', model: 'gemini-2.5-pro', cost: 0.01, input: 900, output: 300, answer: 'final' }),
          llmSpan({ role: 'synthesis', model: 'gemini-2.5-pro', cost: 0.002, priced: false, status: 'error' }),
        ],
      }),
    ],
  })
}

describe('llmStats', () => {
  it('lists calls with the step they sat in', () => {
    const rows = llmCalls(root())
    expect(rows.map((r) => r.step)).toEqual(['decompose_query', 'synthesize', 'synthesize'])
  })

  it('adds up totals', () => {
    const t = totals(llmCalls(root()))
    expect(t.calls).toBe(3)
    expect(t.failed).toBe(1)
    expect(t.unpriced).toBe(1)
    expect(t.inputTokens).toBe(1120)
    expect(t.cost).toBeCloseTo(0.0121)
  })

  it('groups by model and by step, most expensive first', () => {
    const rows = llmCalls(root())
    expect(groupBy(rows, 'model').map((g) => [g.key, g.calls])).toEqual([
      ['google/gemini-2.5-pro', 2],
      ['google/gemini-2.5-flash', 1],
    ])
    expect(groupBy(rows, 'step').map((g) => g.key)).toEqual(['synthesize · synthesis', 'decompose_query · decompose'])
  })

  it('finds the last answer', () => {
    expect(lastAnswer(root())).toBe('answer')
    expect(lastAnswer(span('root'))).toBeNull()
  })

  it('remembers which task run a grafted call came from', () => {
    const task = { ...span('task', { children: [llmSpan()] }), linkedTraceId: 'f'.repeat(32) }
    const rows = llmCalls(span('root', { children: [task] }))
    expect(rows[0].linkedTraceId).toBe('f'.repeat(32))
  })
})
