/** Small builders for hand-made traces in tests. */
import type { IndexRow, Span, Trace } from '../api/types.ts'

let seq = 0

export function resetIds(): void {
  seq = 0
}

const T0 = Date.parse('2026-12-17T10:00:00.000Z')

export function at(ms: number): string {
  return new Date(T0 + ms).toISOString()
}

export function span(name: string, opts: Partial<Span> & { start?: number; children?: Span[] } = {}): Span {
  seq += 1
  const { start = 0, children, ...rest } = opts
  return {
    name,
    seq,
    span_id: `s${String(seq).padStart(11, '0')}`,
    parent_id: null,
    depth: 0,
    started_at: at(start),
    duration_ms: 10,
    status: 'ok',
    ...(children ? { children } : {}),
    ...rest,
  }
}

export function llmSpan(opts: {
  start?: number
  duration?: number
  role?: string
  model?: string
  cost?: number
  priced?: boolean
  input?: number
  output?: number
  prompt?: string
  answer?: string
  attempts?: Record<string, unknown>[]
  status?: Span['status']
  finish?: string
} = {}): Span {
  const attempts = opts.attempts ?? [
    { attempt: 1, source: 'sdk', raw_output: opts.answer ?? 'answer', duration_ms: opts.duration ?? 100, model: opts.model ?? 'gemini-2.5-flash' },
  ]
  return span('llm_call', {
    start: opts.start,
    duration_ms: opts.duration ?? 100,
    status: opts.status ?? 'ok',
    attributes: {
      provider: 'google',
      model: opts.model ?? 'gemini-2.5-flash',
      role: opts.role ?? 'synthesis',
      temperature: 0.3,
      llm_elapsed_ms: opts.duration ?? 100,
      input_tokens: opts.input ?? 100,
      output_tokens: opts.output ?? 20,
      cached_input_tokens: 0,
      cache_write_tokens: 0,
      reasoning_tokens: 0,
      total_tokens: (opts.input ?? 100) + (opts.output ?? 20),
      estimated_cost: opts.cost ?? 0.001,
      priced: opts.priced ?? true,
      model_reported: null,
      attempts: attempts.length,
      validation_failures: null,
      finish_reason: opts.finish ?? 'STOP',
    },
    inputs: {
      messages: [
        { role: 'system', content: 'You are a research synthesis engine.' },
        { role: 'user', content: opts.prompt ?? 'What is Python?' },
      ],
    },
    outputs: { attempts },
  })
}

export function trace(root: Span, extra: Partial<Trace> = {}): Trace {
  let count = 0
  const stack = [root]
  while (stack.length) {
    const s = stack.pop()!
    count += 1
    stack.push(...(s.children ?? []))
  }
  return {
    trace_id: 'a'.repeat(32),
    correlation_id: null,
    endpoint: root.name,
    content_type: 'research',
    started_at: root.started_at,
    duration_ms: root.duration_ms,
    status: 'ok',
    capture_level: 'full',
    dropped_spans: 0,
    span_count: count,
    summary: {
      llm_calls: 0,
      llm_ms: 0,
      input_tokens: 0,
      output_tokens: 0,
      cached_input_tokens: 0,
      reasoning_tokens: 0,
      estimated_cost_usd: 0,
      unpriced_calls: 0,
    },
    llm_usage: [],
    root,
    ...extra,
  }
}

export function row(extra: Partial<IndexRow> & { trace_id: string }): IndexRow {
  return {
    correlation_id: null,
    endpoint: 'POST /api/v1/research',
    content_type: 'research',
    started_at: at(0),
    duration_ms: 1000,
    status: 'ok',
    dropped_spans: 0,
    span_count: 5,
    summary: {
      llm_calls: 1,
      llm_ms: 500,
      input_tokens: 100,
      output_tokens: 20,
      cached_input_tokens: 0,
      reasoning_tokens: 0,
      estimated_cost_usd: 0.001,
      unpriced_calls: 0,
    },
    llm_usage: [],
    ...extra,
  }
}
