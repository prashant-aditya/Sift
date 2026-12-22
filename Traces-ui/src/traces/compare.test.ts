import { beforeEach, describe, expect, it } from 'vitest'
import { formatMs } from '../lib/format.ts'
import { llmSpan, resetIds, span, trace } from '../test/builders.ts'
import { compareTraces, keyedSteps, signedDelta } from './compare.ts'

beforeEach(resetIds)

function run(opts: { synthMs: number; model: string; answer: string; extra?: boolean; cost: number }) {
  const children = [
    span('decompose_query', { duration_ms: 50, children: [llmSpan({ role: 'decompose', model: opts.model, cost: 0.0001 })] }),
    span('synthesize', { duration_ms: opts.synthMs, children: [llmSpan({ role: 'synthesis', model: opts.model, answer: opts.answer, cost: opts.cost })] }),
  ]
  if (opts.extra) children.push(span('cache_store', { duration_ms: 5 }))
  const root = span('POST /api/v1/research', { duration_ms: opts.synthMs + 100, children })
  return trace(root, {
    summary: {
      llm_calls: 2,
      llm_ms: 0,
      input_tokens: 0,
      output_tokens: 0,
      cached_input_tokens: 0,
      reasoning_tokens: 0,
      estimated_cost_usd: opts.cost + 0.0001,
      unpriced_calls: 0,
    },
  })
}

describe('compare', () => {
  it('keys steps by name path with repeat numbers', () => {
    const root = span('root', { children: [span('search'), span('search', { children: [span('x')] })] })
    expect(keyedSteps(root).map((s) => s.key)).toEqual(['', '/search', '/search#2', '/search#2/x'])
  })

  it('lines up steps and LLM calls of two runs', () => {
    const a = run({ synthMs: 400, model: 'gemini-2.5-flash', answer: 'A', cost: 0.001 })
    const b = run({ synthMs: 900, model: 'gemini-2.5-pro', answer: 'B', cost: 0.004, extra: true })
    const c = compareTraces(a, b)

    const synth = c.steps.find((s) => s.key === '/synthesize')!
    expect(synth.deltaMs).toBe(500)
    const added = c.steps.find((s) => s.key === '/cache_store')!
    expect(added.a).toBeNull()
    expect(added.b).not.toBeNull()

    expect(c.llm.map((l) => l.key)).toEqual(['decompose_query · decompose', 'synthesize · synthesis'])
    const synthCall = c.llm[1]
    expect(synthCall.modelChanged).toBe(true)
    expect(synthCall.answerChanged).toBe(true)
    expect(synthCall.promptChanged).toBe(false)

    expect(c.totals.cost[1] - c.totals.cost[0]).toBeCloseTo(0.003)
    expect(c.totals.llm[0].calls).toBe(2)
    expect(c.totals.spans).toEqual([5, 6])
  })

  it('formats signed deltas', () => {
    expect(signedDelta(1500, formatMs)).toBe('+1.50 s')
    expect(signedDelta(-300, formatMs)).toBe('−300 ms')
    expect(signedDelta(0, formatMs)).toBe('same')
    expect(signedDelta(null, formatMs)).toBe('')
  })
})
