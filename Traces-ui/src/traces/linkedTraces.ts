/**
 * Runs linked to a trace: the background tasks it queued (Celery), and for a
 * task, the request that started its chain. Task runs are grafted into the
 * waterfall under the step that queued them. Pure functions.
 *
 * Sift links: the publishing span carries attributes.queued_tasks
 * ["<task name>:<task id 8>"]; each task trace carries task_id,
 * parent_trace_id (the run that queued it) and origin_trace_id (the request
 * that started the chain).
 */
import type { IndexRow, Trace } from '../api/types.ts'
import { parseTime } from '../lib/format.ts'
import type { ViewSpan } from './tree.ts'

/** At most this many linked traces are fetched, this many at a time. */
export const MAX_LINKED = 20
export const LINK_CONCURRENCY = 4

export interface QueuedRef {
  spanId: string
  taskName: string
  taskIdPrefix: string
}

export function queuedTaskRefs(root: ViewSpan): QueuedRef[] {
  const out: QueuedRef[] = []
  const stack: ViewSpan[] = [root]
  while (stack.length) {
    const span = stack.pop() as ViewSpan
    const queued = span.attributes?.queued_tasks
    if (Array.isArray(queued)) {
      for (const item of queued) {
        if (typeof item !== 'string') continue
        const at = item.lastIndexOf(':')
        const taskName = at >= 0 ? item.slice(0, at) : item
        const taskIdPrefix = at >= 0 ? item.slice(at + 1) : ''
        out.push({ spanId: span.span_id, taskName, taskIdPrefix })
      }
    }
    for (const child of span.children ?? []) stack.push(child)
  }
  return out
}

export interface ChainLinks {
  /** The request that started the chain (absent on the request itself). */
  origin: string | null
  /** The run that queued this task. */
  parent: string | null
  /** An upstream service's trace that called this one (X-Correlation-ID). */
  caller: string | null
}

function idOrNull(value: unknown, self: string): string | null {
  return typeof value === 'string' && value && value !== self ? value : null
}

export function chainLinks(doc: Pick<Trace, 'trace_id' | 'origin_trace_id' | 'parent_trace_id' | 'caller_trace_id'>): ChainLinks {
  const parent = idOrNull(doc.parent_trace_id, doc.trace_id)
  const origin = idOrNull(doc.origin_trace_id, doc.trace_id)
  return {
    origin,
    parent: parent === origin ? null : parent,
    caller: idOrNull(doc.caller_trace_id, doc.trace_id),
  }
}

export interface LinkPlan {
  /** Task runs to graft, keyed by the span that queued them. */
  bySpan: Map<string, IndexRow[]>
  /** Other runs of the chain (queued by tasks, or not matched to a span). */
  others: IndexRow[]
}

/**
 * Matches candidate rows (list ?parent_task_id=<this trace>) to the spans
 * that queued them. The trace itself is never a candidate.
 */
export function planLinks(doc: Pick<Trace, 'trace_id' | 'root'>, rows: IndexRow[]): LinkPlan {
  const candidates = rows.filter((r) => r.trace_id !== doc.trace_id)
  const refs = queuedTaskRefs(doc.root)
  const bySpan = new Map<string, IndexRow[]>()
  const used = new Set<string>()
  for (const ref of refs) {
    if (!ref.taskIdPrefix) continue
    const row = candidates.find(
      (r) =>
        !used.has(r.trace_id) &&
        typeof r.task_id === 'string' &&
        r.task_id.startsWith(ref.taskIdPrefix) &&
        (!r.parent_trace_id || r.parent_trace_id === doc.trace_id),
    )
    if (!row) continue
    used.add(row.trace_id)
    const list = bySpan.get(ref.spanId)
    if (list) list.push(row)
    else bySpan.set(ref.spanId, [row])
  }
  const others = candidates
    .filter((r) => !used.has(r.trace_id))
    .toSorted((a, b) => a.started_at.localeCompare(b.started_at))
  return { bySpan, others }
}

/** Trace ids to fetch for grafting, capped at MAX_LINKED. */
export function idsToFetch(plan: LinkPlan): string[] {
  const ids: string[] = []
  for (const rows of plan.bySpan.values()) for (const r of rows) ids.push(r.trace_id)
  return ids.slice(0, MAX_LINKED)
}

function shiftIso(iso: string, deltaMs: number): string {
  const t = parseTime(iso)
  return t === null || deltaMs === 0 ? iso : new Date(t + deltaMs).toISOString()
}

function cloneShifted(span: ViewSpan, deltaMs: number): ViewSpan {
  return {
    ...span,
    started_at: shiftIso(span.started_at, deltaMs),
    children: span.children?.map((c) => cloneShifted(c, deltaMs)),
  }
}

/**
 * Returns a new tree with each linked trace's root appended under the span
 * that queued it. A task that seems to start before the span that queued it
 * (clocks of two hosts differ) is shifted to start with that span.
 */
export function graft(root: ViewSpan, linked: Map<string, Trace[]>): ViewSpan {
  if (!linked.size) return root
  function visit(span: ViewSpan): ViewSpan {
    const children = (span.children ?? []).map(visit)
    const extra = linked.get(span.span_id) ?? []
    if (!extra.length) return children.length ? { ...span, children } : span
    const spanStart = parseTime(span.started_at) ?? 0
    const grafted = extra.map((doc) => {
      const start = parseTime(doc.root.started_at) ?? spanStart
      const delta = start < spanStart ? spanStart - start : 0
      const moved = cloneShifted(doc.root, delta)
      return { ...moved, linkedTraceId: doc.trace_id, linkedContentType: doc.content_type }
    })
    return { ...span, children: [...children, ...grafted.toSorted((a, b) => a.started_at.localeCompare(b.started_at))] }
  }
  return visit(root)
}
