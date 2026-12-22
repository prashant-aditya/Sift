/** Per-trace LLM statistics, read from the `llm_call` spans. Pure functions. */
import type { Span } from '../api/types.ts'
import { llmCallView, type LlmCallView } from './llmPayload.ts'
import { walk, type ViewSpan } from './tree.ts'

export interface LlmCallRow {
  span: ViewSpan
  /** Name of the span the call sat in: the step its cost belongs to. */
  step: string
  view: LlmCallView
  /** For grafted task spans: the task trace the call belongs to. */
  linkedTraceId?: string
}

export function llmCalls(root: ViewSpan): LlmCallRow[] {
  const rows: LlmCallRow[] = []
  const linkedOf = new Map<string, string | undefined>()
  walk(root, (span, parent) => {
    const linked = span.linkedTraceId ?? (parent ? linkedOf.get(parent.span_id) : undefined)
    linkedOf.set(span.span_id, linked)
    const view = llmCallView(span)
    if (view) rows.push({ span, step: parent?.name ?? '(root)', view, linkedTraceId: linked })
  })
  return rows
}

export interface LlmTotals {
  calls: number
  failed: number
  unpriced: number
  retried: number
  inputTokens: number
  outputTokens: number
  cachedInputTokens: number
  reasoningTokens: number
  cost: number
  elapsedMs: number
  cut: number
}

export function emptyTotals(): LlmTotals {
  return {
    calls: 0,
    failed: 0,
    unpriced: 0,
    retried: 0,
    inputTokens: 0,
    outputTokens: 0,
    cachedInputTokens: 0,
    reasoningTokens: 0,
    cost: 0,
    elapsedMs: 0,
    cut: 0,
  }
}

function add(t: LlmTotals, v: LlmCallView): void {
  t.calls += 1
  if (v.failed) t.failed += 1
  if (!v.priced) t.unpriced += 1
  if (v.attemptCount > 1) t.retried += 1
  t.inputTokens += v.inputTokens
  t.outputTokens += v.outputTokens
  t.cachedInputTokens += v.cachedInputTokens
  t.reasoningTokens += v.reasoningTokens
  t.cost += v.cost ?? 0
  t.elapsedMs += v.elapsedMs ?? 0
  t.cut += v.cut
}

export function totals(rows: LlmCallRow[]): LlmTotals {
  const t = emptyTotals()
  for (const row of rows) add(t, row.view)
  return t
}

export interface LlmGroup extends LlmTotals {
  key: string
  label: string
}

/** Totals per model (provider/model) or per step·role, most expensive first. */
export function groupBy(rows: LlmCallRow[], by: 'model' | 'step'): LlmGroup[] {
  const groups = new Map<string, LlmGroup>()
  for (const row of rows) {
    const v = row.view
    const key =
      by === 'model'
        ? `${v.provider ?? '?'}/${v.modelReported ?? v.model ?? '?'}`
        : `${row.step} · ${v.role ?? 'llm'}`
    let group = groups.get(key)
    if (!group) {
      group = { ...emptyTotals(), key, label: key }
      groups.set(key, group)
    }
    add(group, v)
  }
  return [...groups.values()].toSorted((a, b) => b.cost - a.cost || b.calls - a.calls || a.key.localeCompare(b.key))
}

/** The answer text of the run's last successful call (handy in headers). */
export function lastAnswer(root: Span): string | null {
  const rows = llmCalls(root)
  for (let i = rows.length - 1; i >= 0; i--) {
    if (rows[i].view.answer) return rows[i].view.answer
  }
  return null
}
