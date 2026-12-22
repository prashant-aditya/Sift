/** Walking and laying out a span tree. Pure functions. */
import type { Span } from '../api/types.ts'
import { parseTime } from '../lib/format.ts'

/** A span grafted in from another trace (a queued task) carries its trace id. */
export interface ViewSpan extends Span {
  children?: ViewSpan[]
  linkedTraceId?: string
  linkedContentType?: string
}

export interface FlatSpan {
  span: ViewSpan
  depth: number
  /** Start, relative to the root's start. */
  offsetMs: number
  /** Duration; an unfinished span runs to the end of its parent. */
  durationMs: number
  hasChildren: boolean
  /** Nearest ancestor trace id for grafted spans. */
  linkedTraceId?: string
}

export function walk(root: ViewSpan, fn: (span: ViewSpan, parent: ViewSpan | null) => void): void {
  const stack: [ViewSpan, ViewSpan | null][] = [[root, null]]
  while (stack.length) {
    const [span, parent] = stack.pop()!
    fn(span, parent)
    const children = span.children ?? []
    for (let i = children.length - 1; i >= 0; i--) stack.push([children[i], span])
  }
}

export function allSpans(root: ViewSpan): ViewSpan[] {
  const out: ViewSpan[] = []
  walk(root, (s) => out.push(s))
  return out
}

export function findSpan(root: ViewSpan, spanId: string | null | undefined): ViewSpan | null {
  if (!spanId) return null
  let found: ViewSpan | null = null
  walk(root, (s) => {
    if (!found && s.span_id === spanId) found = s
  })
  return found
}

/** Ancestors of a span, root first, not including the span itself. */
export function ancestors(root: ViewSpan, spanId: string): ViewSpan[] {
  const path: ViewSpan[] = []
  function visit(span: ViewSpan): boolean {
    if (span.span_id === spanId) return true
    path.push(span)
    for (const child of span.children ?? []) if (visit(child)) return true
    path.pop()
    return false
  }
  return visit(root) ? path : []
}

/** Name of the span an `llm_call` sat in: its cost step. */
export function parentName(root: ViewSpan, spanId: string): string | null {
  const chain = ancestors(root, spanId)
  return chain.length ? chain[chain.length - 1].name : null
}

/**
 * Depth-first rows for the waterfall, skipping the children of collapsed
 * spans. Offsets are relative to the root's start.
 */
export function flatten(root: ViewSpan, collapsed: ReadonlySet<string> = new Set()): FlatSpan[] {
  const t0 = parseTime(root.started_at) ?? 0
  const rows: FlatSpan[] = []
  function visit(span: ViewSpan, depth: number, parentEnd: number, linked: string | undefined) {
    const start = parseTime(span.started_at)
    const offsetMs = start === null ? 0 : Math.max(0, start - t0)
    const durationMs =
      typeof span.duration_ms === 'number' ? span.duration_ms : Math.max(0, parentEnd - offsetMs)
    const linkedTraceId = span.linkedTraceId ?? linked
    const children = span.children ?? []
    rows.push({ span, depth, offsetMs, durationMs, hasChildren: children.length > 0, linkedTraceId })
    if (collapsed.has(span.span_id)) return
    for (const child of children) visit(child, depth + 1, offsetMs + durationMs, linkedTraceId)
  }
  visit(root, 0, typeof root.duration_ms === 'number' ? root.duration_ms : 0, root.linkedTraceId)
  return rows
}

/** The time window the waterfall must show (grafted tasks may end late). */
export function timelineEnd(rows: FlatSpan[]): number {
  let end = 0
  for (const row of rows) end = Math.max(end, row.offsetMs + row.durationMs)
  return Math.max(end, 1)
}

/** Span ids that have children: the "collapse all" set. */
export function parentIds(root: ViewSpan): string[] {
  const ids: string[] = []
  walk(root, (s) => {
    if (s.children?.length && s !== root) ids.push(s.span_id)
  })
  return ids
}

export function countSpans(root: ViewSpan): number {
  let n = 0
  walk(root, () => n++)
  return n
}
