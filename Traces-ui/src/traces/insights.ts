/**
 * What is worth knowing about a trace before reading it: failures, money
 * that was not counted, data that was cut, slow steps. Pure function.
 */
import type { Trace } from '../api/types.ts'
import { formatMs, formatPercent, plural } from '../lib/format.ts'
import { cutCharsDeep, isLlmCall } from './llmPayload.ts'
import { llmCalls } from './llmStats.ts'
import { allSpans, type ViewSpan } from './tree.ts'

export type InsightLevel = 'error' | 'warn' | 'info'

export interface Insight {
  id: string
  level: InsightLevel
  title: string
  detail?: string
  /** Span to select when the insight is clicked. */
  spanId?: string
}

/** A step must take at least this long, and this share of the run, to be called slow. */
export const SLOW_MIN_MS = 1000
export const SLOW_SHARE = 0.5

/** The deepest failed span: where the error started, not where it surfaced. */
export function rootCause(root: ViewSpan): ViewSpan | null {
  let best: ViewSpan | null = null
  let bestDepth = -1
  const stack: [ViewSpan, number][] = [[root, 0]]
  while (stack.length) {
    const [span, depth] = stack.pop()!
    if (span.status === 'error' && span.error && depth > bestDepth) {
      best = span
      bestDepth = depth
    }
    for (const child of span.children ?? []) stack.push([child, depth + 1])
  }
  return best
}

export function traceInsights(doc: Trace, root: ViewSpan = doc.root): Insight[] {
  const out: Insight[] = []
  const spans = allSpans(root)

  // --- failures -----------------------------------------------------------
  const cause = rootCause(root)
  if (doc.status === 'error' || cause) {
    const status = typeof doc.http_status === 'number' && doc.http_status >= 400 ? ` (HTTP ${doc.http_status})` : ''
    out.push({
      id: 'failed',
      level: 'error',
      title: cause ? `Failed in ${cause.name}${status}` : `Run failed${status}`,
      detail: cause?.error ? `${cause.error.type}: ${cause.error.message}` : undefined,
      spanId: cause?.span_id,
    })
  }
  const failedSteps = spans.filter((span) => span.status === 'error' && span !== root)
  if (failedSteps.length > 1) {
    out.push({
      id: 'failed-steps',
      level: 'warn',
      title: `${plural(failedSteps.length, 'step')} ended in an error`,
      detail: 'Errors also bubble up to the steps that contained them.',
      spanId: failedSteps[0].span_id,
    })
  }

  // --- LLM money and attempts --------------------------------------------
  const calls = llmCalls(root)
  const unpriced = calls.filter((c) => !c.view.priced)
  if (unpriced.length) {
    const models = [...new Set(unpriced.map((c) => c.view.modelReported ?? c.view.model ?? '?'))]
    out.push({
      id: 'unpriced',
      level: 'warn',
      title: `${plural(unpriced.length, 'LLM call')} with no price`,
      detail: `Counted as $0. Add ${models.join(', ')} to pricing.py or LLM_PRICING_OVERRIDES.`,
      spanId: unpriced[0].span.span_id,
    })
  }
  const noUsage = calls.filter((c) => c.view.attempts.some((a) => a.usageUnknown))
  if (noUsage.length) {
    out.push({
      id: 'usage-unknown',
      level: 'warn',
      title: `${plural(noUsage.length, 'stream')} reported no token counts`,
      detail: 'Their cost shows as $0 even though they are marked priced.',
      spanId: noUsage[0].span.span_id,
    })
  }
  const retried = calls.filter((c) => c.view.attemptCount > 1 || c.view.attempts.some((a) => a.failed))
  if (retried.length) {
    const failedAttempts = retried.reduce((n, c) => n + c.view.attempts.filter((a) => a.failed).length, 0)
    out.push({
      id: 'retries',
      level: 'warn',
      title: `${plural(retried.length, 'LLM call')} needed more than one attempt`,
      detail: failedAttempts ? `${plural(failedAttempts, 'attempt')} failed.` : undefined,
      spanId: retried[0].span.span_id,
    })
  }
  const lengthCut = calls.filter((c) => /^(max_tokens|length|MAX_TOKENS)$/.test(c.view.finishReason ?? ''))
  if (lengthCut.length) {
    out.push({
      id: 'max-tokens',
      level: 'warn',
      title: `${plural(lengthCut.length, 'answer')} stopped at the token limit`,
      detail: `finish_reason ${lengthCut[0].view.finishReason}`,
      spanId: lengthCut[0].span.span_id,
    })
  }

  // --- what the trace does not show ---------------------------------------
  if (doc.dropped_spans > 0) {
    out.push({
      id: 'dropped',
      level: 'warn',
      title: `${plural(doc.dropped_spans, 'step')} not recorded`,
      detail: 'The run passed TRACE_MAX_SPANS. Totals in the header still include their LLM cost.',
    })
  }
  const cutSpans = spans
    .map((span) => ({ span, n: cutCharsDeep(span.inputs) + cutCharsDeep(span.outputs) }))
    .filter((c) => c.n > 0)
  const cutTotal = cutSpans.reduce((n, c) => n + c.n, 0)
  if (cutTotal > 0) {
    out.push({
      id: 'cut',
      level: 'info',
      title: `${plural(cutTotal, 'char')} cut from ${plural(cutSpans.length, 'step')}`,
      detail: 'Fields longer than TRACE_MAX_FIELD_CHARS keep only their start. Missing text at the end is not missing from the call.',
      spanId: cutSpans[0].span.span_id,
    })
  }
  if (doc.capture_level !== 'full') {
    out.push({
      id: 'capture',
      level: 'info',
      title: `Capture level is "${doc.capture_level}"`,
      detail: 'Prompts and answers were not kept; timings, tokens and cost were.',
    })
  }
  const unfinished = spans.find((span) => span.attributes?.unfinished === true)
  if (unfinished) {
    out.push({
      id: 'unfinished',
      level: 'warn',
      title: `${unfinished.name} never closed`,
      detail: 'Its duration runs to the end of the run.',
      spanId: unfinished.span_id,
    })
  }

  // --- time ----------------------------------------------------------------
  const total = typeof doc.duration_ms === 'number' ? doc.duration_ms : 0
  if (total >= SLOW_MIN_MS) {
    // The deepest step that still dominates the run (not the root, not an
    // LLM call: those have their own line, not a grafted task).
    const dominant = spans.filter((span) => {
      const d = span.duration_ms ?? 0
      return span !== root && !span.linkedTraceId && !isLlmCall(span) && d >= SLOW_MIN_MS && d / total >= SLOW_SHARE
    })
    const s = dominant.reduce<ViewSpan | null>((best, span) => (!best || span.depth >= best.depth ? span : best), null)
    if (s) {
      out.push({
        id: 'slow',
        level: 'info',
        title: `${s.name} took ${formatPercent((s.duration_ms ?? 0) / total)} of the run`,
        detail: formatMs(s.duration_ms),
        spanId: s.span_id,
      })
    }
    const llmShare = calls.reduce((n, c) => n + (c.linkedTraceId ? 0 : (c.view.elapsedMs ?? 0)), 0) / total
    if (llmShare >= 0.05) {
      out.push({
        id: 'llm-share',
        level: 'info',
        title: `LLM calls took ${formatPercent(Math.min(1, llmShare))} of the run time`,
      })
    }
  }

  const skipped = spans.filter((span) => span.status === 'skipped').length
  if (skipped) out.push({ id: 'skipped', level: 'info', title: `${plural(skipped, 'step')} skipped` })

  const order: Record<InsightLevel, number> = { error: 0, warn: 1, info: 2 }
  return out.toSorted((a, b) => order[a.level] - order[b.level])
}
