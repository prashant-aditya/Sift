import { beforeEach, describe, expect, it } from 'vitest'
import { llmSpan, resetIds, span, trace } from '../test/builders.ts'
import { rootCause, traceInsights } from './insights.ts'

beforeEach(resetIds)

const ids = (t: ReturnType<typeof trace>) => traceInsights(t).map((i) => i.id)

describe('insights', () => {
  it('says nothing about a clean, quick run', () => {
    const root = span('POST /api/v1/research', { duration_ms: 200, children: [llmSpan()] })
    expect(traceInsights(trace(root))).toEqual([])
  })

  it('points a failure at the deepest failed step', () => {
    const inner = span('search:arxiv', { status: 'error', error: { type: 'TimeoutError', message: 'took too long' } })
    const mid = span('source_fanout', { status: 'error', error: { type: 'TimeoutError', message: 'took too long' }, children: [inner] })
    const root = span('POST /api/v1/research', { status: 'error', children: [mid] })
    const t = trace(root, { status: 'error', http_status: 500 })
    expect(rootCause(root)).toBe(inner)
    const [first] = traceInsights(t)
    expect(first).toMatchObject({ id: 'failed', level: 'error', spanId: inner.span_id })
    expect(first.title).toContain('search:arxiv')
    expect(first.title).toContain('HTTP 500')
    expect(ids(t)).toContain('failed-steps')
  })

  it('warns about unpriced calls, retries, missing usage and length stops', () => {
    const root = span('root', {
      children: [
        llmSpan({ priced: false, model: 'mystery-1' }),
        llmSpan({
          attempts: [
            { attempt: 1, source: 'sdk', api_error: 'RateLimitError' },
            { attempt: 2, source: 'sdk', raw_output: 'ok', usage_unknown: true },
          ],
        }),
        llmSpan({ finish: 'MAX_TOKENS' }),
      ],
    })
    const insights = traceInsights(trace(root))
    const unpriced = insights.find((i) => i.id === 'unpriced')!
    expect(unpriced.detail).toContain('mystery-1')
    expect(insights.map((i) => i.id)).toEqual(expect.arrayContaining(['retries', 'usage-unknown', 'max-tokens']))
    expect(insights.every((i) => i.level !== 'error')).toBe(true)
  })

  it('reports dropped steps, cut text and the capture level', () => {
    const root = span('root', { inputs: { body: 'x…[truncated 500 chars]' } })
    const t = trace(root, { dropped_spans: 3, capture_level: 'summary' })
    const insights = traceInsights(t)
    expect(insights.find((i) => i.id === 'cut')!.title).toBe('500 chars cut from 1 step')
    expect(ids(t)).toEqual(expect.arrayContaining(['dropped', 'capture']))
  })

  it('names the deepest step that dominates a slow run', () => {
    const slowInner = span('dense_retrieve', { duration_ms: 3000 })
    const slow = span('hybrid_retrieve', { duration_ms: 3500, children: [slowInner] })
    const root = span('root', { duration_ms: 4000, children: [slow, llmSpan({ duration: 400 })] })
    const insights = traceInsights(trace(root))
    const s = insights.find((i) => i.id === 'slow')!
    expect(s.spanId).toBe(slowInner.span_id)
    expect(s.title).toBe('dense_retrieve took 75% of the run')
    expect(insights.find((i) => i.id === 'llm-share')!.title).toContain('10%')
  })

  it('sorts errors before warnings before notes', () => {
    const root = span('root', {
      status: 'error',
      error: { type: 'X', message: 'y' },
      inputs: { a: 'b…[truncated 2 chars]' },
      children: [llmSpan({ priced: false })],
    })
    const levels = traceInsights(trace(root, { status: 'error' })).map((i) => i.level)
    expect(levels).toEqual(levels.toSorted((a, b) => ['error', 'warn', 'info'].indexOf(a) - ['error', 'warn', 'info'].indexOf(b)))
  })
})
