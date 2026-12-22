import { beforeEach, describe, expect, it } from 'vitest'
import { llmSpan, resetIds, span } from '../test/builders.ts'
import { ancestors, countSpans, findSpan, flatten, parentIds, parentName, timelineEnd } from './tree.ts'

function sample() {
  const call = llmSpan({ start: 120, duration: 300 })
  const synth = span('synthesize', { start: 100, duration_ms: 400, children: [call] })
  const fan = span('source_fanout', { start: 10, duration_ms: 80, children: [span('search:arxiv', { start: 12, duration_ms: 60 })] })
  const root = span('POST /api/v1/research', { duration_ms: 600, children: [fan, synth] })
  return { root, synth, call, fan }
}

beforeEach(resetIds)

describe('tree', () => {
  it('flattens depth-first with offsets from the root start', () => {
    const { root } = sample()
    const rows = flatten(root)
    expect(rows.map((r) => r.span.name)).toEqual(['POST /api/v1/research', 'source_fanout', 'search:arxiv', 'synthesize', 'llm_call'])
    expect(rows.map((r) => r.depth)).toEqual([0, 1, 2, 1, 2])
    expect(rows[4].offsetMs).toBe(120)
    expect(rows[0].hasChildren).toBe(true)
  })

  it('skips the children of collapsed spans', () => {
    const { root, fan } = sample()
    expect(flatten(root, new Set([fan.span_id])).map((r) => r.span.name)).not.toContain('search:arxiv')
  })

  it('runs an unfinished span to its parent end', () => {
    const open = span('cache_store', { start: 500, duration_ms: null })
    const root = span('root', { duration_ms: 600, children: [open] })
    expect(flatten(root)[1].durationMs).toBe(100)
  })

  it('finds spans, ancestors and the parent step', () => {
    const { root, call, synth } = sample()
    expect(findSpan(root, call.span_id)).toBe(call)
    expect(findSpan(root, 'nope')).toBeNull()
    expect(ancestors(root, call.span_id).map((s) => s.name)).toEqual(['POST /api/v1/research', 'synthesize'])
    expect(parentName(root, call.span_id)).toBe(synth.name)
    expect(countSpans(root)).toBe(5)
    expect(parentIds(root)).toHaveLength(2)
  })

  it('sizes the timeline to the latest end', () => {
    const { root } = sample()
    expect(timelineEnd(flatten(root))).toBe(600)
  })
})
