/**
 * Side-by-side comparison of two traces. Steps are matched by their path of
 * names (with an occurrence number for repeats), LLM calls by step, role and
 * occurrence. Pure functions.
 */
import type { Trace } from '../api/types.ts'
import { llmCalls, totals, type LlmCallRow, type LlmTotals } from './llmStats.ts'
import type { LlmCallView } from './llmPayload.ts'
import type { ViewSpan } from './tree.ts'

export interface StepSide {
  spanId: string
  durationMs: number | null
  status: ViewSpan['status']
}

export interface StepDiff {
  key: string
  name: string
  depth: number
  a: StepSide | null
  b: StepSide | null
  /** b − a, when both ran and both have a duration. */
  deltaMs: number | null
}

export interface LlmSide {
  spanId: string
  model: string | null
  inputTokens: number
  outputTokens: number
  cost: number | null
  elapsedMs: number | null
  answer: string | null
  prompt: string
}

export interface LlmDiff {
  key: string
  step: string
  role: string
  a: LlmSide | null
  b: LlmSide | null
  promptChanged: boolean
  answerChanged: boolean
  modelChanged: boolean
}

export interface TraceComparison {
  a: Trace
  b: Trace
  totals: {
    durationMs: [number | null, number | null]
    cost: [number, number]
    llm: [LlmTotals, LlmTotals]
    spans: [number, number]
  }
  steps: StepDiff[]
  llm: LlmDiff[]
}

/** Steps in depth-first order. Keys look like "/synthesize/llm_call#2"; the root is "". */
export function keyedSteps(root: ViewSpan): { key: string; span: ViewSpan }[] {
  const out: { key: string; span: ViewSpan }[] = []
  function visit(span: ViewSpan, parentKey: string, counts: Map<string, number>) {
    const n = (counts.get(span.name) ?? 0) + 1
    counts.set(span.name, n)
    const key = `${parentKey}/${span.name}${n > 1 ? `#${n}` : ''}`
    out.push({ key, span })
    const childCounts = new Map<string, number>()
    for (const child of span.children ?? []) visit(child, key, childCounts)
  }
  // The root is keyed by position, so two different endpoints still line up.
  out.push({ key: '', span: root })
  const counts = new Map<string, number>()
  for (const child of root.children ?? []) visit(child, '', counts)
  return out
}

function side(span: ViewSpan): StepSide {
  return { spanId: span.span_id, durationMs: span.duration_ms, status: span.status }
}

export function compareSteps(a: ViewSpan, b: ViewSpan): StepDiff[] {
  const right = keyedSteps(b)
  const rightByKey = new Map(right.map((s) => [s.key, s.span]))
  const seen = new Set<string>()
  const out: StepDiff[] = []
  const push = (key: string, sa: ViewSpan | null, sb: ViewSpan | null) => {
    const ref = (sa ?? sb) as ViewSpan
    const da = sa?.duration_ms
    const db = sb?.duration_ms
    out.push({
      key,
      name: key === '' ? 'whole run' : ref.name,
      depth: key === '' ? 0 : key.split('/').length - 1,
      a: sa ? side(sa) : null,
      b: sb ? side(sb) : null,
      deltaMs: typeof da === 'number' && typeof db === 'number' ? db - da : null,
    })
  }
  for (const { key, span } of keyedSteps(a)) {
    seen.add(key)
    push(key, span, rightByKey.get(key) ?? null)
  }
  for (const { key, span } of right) {
    if (!seen.has(key)) push(key, null, span)
  }
  return out
}

function promptText(view: LlmCallView): string {
  return view.messages.map((m) => `${m.role}: ${m.content}`).join('\n\n')
}

function llmSide(row: LlmCallRow): LlmSide {
  const view = row.view
  return {
    spanId: row.span.span_id,
    model: view.modelReported ?? view.model,
    inputTokens: view.inputTokens,
    outputTokens: view.outputTokens,
    cost: view.cost,
    elapsedMs: view.elapsedMs,
    answer: view.answer,
    prompt: promptText(view),
  }
}

function keyedCalls(root: ViewSpan): { key: string; row: LlmCallRow }[] {
  const counts = new Map<string, number>()
  return llmCalls(root).map((row) => {
    const base = `${row.step} · ${row.view.role ?? 'llm'}`
    const n = (counts.get(base) ?? 0) + 1
    counts.set(base, n)
    return { key: n > 1 ? `${base} #${n}` : base, row }
  })
}

export function compareLlm(a: ViewSpan, b: ViewSpan): LlmDiff[] {
  const right = keyedCalls(b)
  const rightByKey = new Map(right.map((k) => [k.key, k.row]))
  const out: LlmDiff[] = []
  const seen = new Set<string>()
  const push = (key: string, ra: LlmCallRow | null, rb: LlmCallRow | null) => {
    const ref = (ra ?? rb) as LlmCallRow
    const sa = ra ? llmSide(ra) : null
    const sb = rb ? llmSide(rb) : null
    out.push({
      key,
      step: ref.step,
      role: ref.view.role ?? 'llm',
      a: sa,
      b: sb,
      promptChanged: Boolean(sa && sb && sa.prompt !== sb.prompt),
      answerChanged: Boolean(sa && sb && sa.answer !== sb.answer),
      modelChanged: Boolean(sa && sb && sa.model !== sb.model),
    })
  }
  for (const { key, row } of keyedCalls(a)) {
    seen.add(key)
    push(key, row, rightByKey.get(key) ?? null)
  }
  for (const { key, row } of right) if (!seen.has(key)) push(key, null, row)
  return out
}

function spanCount(root: ViewSpan): number {
  let n = 1
  for (const child of root.children ?? []) n += spanCount(child)
  return n
}

function costOf(t: Trace): number {
  return typeof t.summary?.estimated_cost_usd === 'number' ? t.summary.estimated_cost_usd : 0
}

export function compareTraces(a: Trace, b: Trace): TraceComparison {
  return {
    a,
    b,
    totals: {
      durationMs: [a.duration_ms, b.duration_ms],
      cost: [costOf(a), costOf(b)],
      llm: [totals(llmCalls(a.root)), totals(llmCalls(b.root))],
      spans: [spanCount(a.root), spanCount(b.root)],
    },
    steps: compareSteps(a.root, b.root),
    llm: compareLlm(a.root, b.root),
  }
}

/** "+1.2 s" / "−300 ms" / "same". */
export function signedDelta(delta: number | null, format: (n: number) => string): string {
  if (delta === null) return ''
  if (delta === 0) return 'same'
  return `${delta > 0 ? '+' : '−'}${format(Math.abs(delta))}`
}
