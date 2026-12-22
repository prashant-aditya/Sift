import { beforeEach, describe, expect, it } from 'vitest'
import { at, resetIds, row, span, trace } from '../test/builders.ts'
import { flatten } from './tree.ts'
import { MAX_LINKED, chainLinks, graft, idsToFetch, planLinks, queuedTaskRefs } from './linkedTraces.ts'

beforeEach(resetIds)

function request() {
  const chord = span('celery_chord', {
    start: 100,
    duration_ms: 2000,
    attributes: { queued_tasks: ['workers.tasks.search_source:aaaa1111', 'workers.tasks.search_source:bbbb2222'] },
  })
  const root = span('POST /api/v1/research', { duration_ms: 3000, children: [chord] })
  return { doc: trace(root, { trace_id: 'r'.repeat(32) }), chord }
}

const taskA = row({ trace_id: 'a'.repeat(32), task_id: 'aaaa1111-0000', parent_trace_id: 'r'.repeat(32), origin_trace_id: 'r'.repeat(32), started_at: at(300) })
const taskB = row({ trace_id: 'b'.repeat(32), task_id: 'bbbb2222-0000', parent_trace_id: 'r'.repeat(32), origin_trace_id: 'r'.repeat(32), started_at: at(250) })
const callback = row({ trace_id: 'c'.repeat(32), task_id: 'cccc3333-0000', parent_trace_id: 'b'.repeat(32), origin_trace_id: 'r'.repeat(32), started_at: at(1500) })

describe('linked traces', () => {
  it('reads queued task refs from span attributes', () => {
    const { doc, chord } = request()
    expect(queuedTaskRefs(doc.root)).toEqual([
      { spanId: chord.span_id, taskName: 'workers.tasks.search_source', taskIdPrefix: 'aaaa1111' },
      { spanId: chord.span_id, taskName: 'workers.tasks.search_source', taskIdPrefix: 'bbbb2222' },
    ])
  })

  it('matches tasks to the span that queued them; the rest go to "others"', () => {
    const { doc, chord } = request()
    const ownRow = row({ trace_id: doc.trace_id })
    const plan = planLinks(doc, [callback, taskB, taskA, ownRow])
    expect(plan.bySpan.get(chord.span_id)!.map((r) => r.trace_id)).toEqual([taskA.trace_id, taskB.trace_id])
    expect(plan.others.map((r) => r.trace_id)).toEqual([callback.trace_id])
    expect(idsToFetch(plan)).toEqual([taskA.trace_id, taskB.trace_id])
  })

  it('caps how many traces are fetched', () => {
    const attrs = { queued_tasks: Array.from({ length: 30 }, (_, i) => `t:${String(i).padStart(8, '0')}`) }
    const root = span('root', { attributes: attrs })
    const doc = trace(root, { trace_id: 'r'.repeat(32) })
    const rows = Array.from({ length: 30 }, (_, i) => row({ trace_id: `x${i}`, task_id: `${String(i).padStart(8, '0')}-z` }))
    expect(idsToFetch(planLinks(doc, rows))).toHaveLength(MAX_LINKED)
  })

  it('names origin, parent and caller links', () => {
    expect(chainLinks({ trace_id: 'c', origin_trace_id: 'r', parent_trace_id: 'b' })).toEqual({ origin: 'r', parent: 'b', caller: null })
    expect(chainLinks({ trace_id: 'a', origin_trace_id: 'r', parent_trace_id: 'r' })).toEqual({ origin: 'r', parent: null, caller: null })
    expect(chainLinks({ trace_id: 'r', origin_trace_id: 'r' })).toEqual({ origin: null, parent: null, caller: null })
  })

  it('grafts task roots under the calling span and shifts early clocks', () => {
    const { doc, chord } = request()
    const taskRoot = span('workers.tasks.search_source', { start: 50, duration_ms: 400, children: [span('search:arxiv', { start: 60 })] })
    const task = trace(taskRoot, { trace_id: 'a'.repeat(32), content_type: 'source_search' })
    const tree = graft(doc.root, new Map([[chord.span_id, [task]]]))
    const rows = flatten(tree)
    const grafted = rows.find((r) => r.span.name === 'workers.tasks.search_source')!
    expect(grafted.depth).toBe(2)
    expect(grafted.linkedTraceId).toBe(task.trace_id)
    // Started "before" the chord (other host's clock): moved to the chord start.
    expect(grafted.offsetMs).toBe(100)
    expect(rows.find((r) => r.span.name === 'search:arxiv')!.offsetMs).toBe(110)
    expect(rows.find((r) => r.span.name === 'search:arxiv')!.linkedTraceId).toBe(task.trace_id)
    // The input tree is untouched.
    expect(chord.children).toBeUndefined()
  })

  it('returns the same tree when nothing is linked', () => {
    const { doc } = request()
    expect(graft(doc.root, new Map())).toBe(doc.root)
  })
})
