/**
 * Reads an `llm_call` span (blueprint 3.3) into what the LLM view shows:
 * messages, attempts, tokens, cost, and the "cut chars" left by truncation.
 */
import type { LlmAttempt, LlmCallAttributes, Span } from '../api/types.ts'
import { isNum } from '../lib/format.ts'

export const LLM_CALL = 'llm_call'

/** The backend's truncation marker, exactly: `…[truncated N chars]`. */
export const TRUNCATION_RE = /…\[truncated (\d+) chars\]/g

export function isLlmCall(span: Pick<Span, 'name'>): boolean {
  return span.name === LLM_CALL
}

/** Characters cut from a captured string (0 when it is whole). */
export function cutChars(text: unknown): number {
  if (typeof text !== 'string') return 0
  let total = 0
  for (const match of text.matchAll(TRUNCATION_RE)) total += Number(match[1])
  return total
}

/** Characters cut anywhere inside a captured value (strings, lists, objects). */
export function cutCharsDeep(value: unknown, depth = 0): number {
  if (typeof value === 'string') return cutChars(value)
  if (depth > 8 || value === null || typeof value !== 'object') return 0
  let total = 0
  for (const item of Array.isArray(value) ? value : Object.values(value)) total += cutCharsDeep(item, depth + 1)
  return total
}

/** The real length of a captured string: captured length − marker + N. */
export function originalLength(text: string): number {
  let length = text.length
  for (const match of text.matchAll(TRUNCATION_RE)) length += Number(match[1]) - match[0].length
  return length
}

export interface MessageView {
  role: string
  content: string
  cut: number
  chars: number
}

export interface AttemptView {
  attempt: number
  source: string
  model: string | null
  durationMs: number | null
  inputTokens: number | null
  outputTokens: number | null
  cachedInputTokens: number | null
  reasoningTokens: number | null
  finishReason: string | null
  rawOutput: string | null
  rawOutputCut: number
  apiError: string | null
  validationError: string | null
  usageUnknown: boolean
  params: Record<string, unknown>
  reaskMessages: MessageView[]
  failed: boolean
}

export interface LlmCallView {
  provider: string | null
  model: string | null
  modelReported: string | null
  role: string | null
  /** Settings passed to the call (temperature, max_tokens, effort ...). */
  settings: Record<string, unknown>
  elapsedMs: number | null
  inputTokens: number
  outputTokens: number
  cachedInputTokens: number
  cacheWriteTokens: number
  reasoningTokens: number
  totalTokens: number
  cost: number | null
  priced: boolean
  attemptCount: number
  validationFailures: number
  finishReason: string | null
  messages: MessageView[]
  responseModel: string | null
  attempts: AttemptView[]
  /** The answer: last successful attempt's raw output, if any. */
  answer: string | null
  result: unknown
  rawResponse: unknown
  /** Every char cut from messages and outputs. */
  cut: number
  failed: boolean
}

const KNOWN_ATTRS = new Set([
  'provider',
  'model',
  'role',
  'llm_elapsed_ms',
  'input_tokens',
  'output_tokens',
  'cached_input_tokens',
  'cache_write_tokens',
  'reasoning_tokens',
  'total_tokens',
  'estimated_cost',
  'priced',
  'model_reported',
  'attempts',
  'validation_failures',
  'finish_reason',
  'unfinished',
])

function asText(value: unknown): string {
  if (typeof value === 'string') return value
  if (value === null || value === undefined) return ''
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function strOrNull(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function numOrNull(value: unknown): number | null {
  return isNum(value) ? value : null
}

function num(value: unknown): number {
  return isNum(value) ? value : 0
}

export function toMessages(value: unknown): MessageView[] {
  if (!Array.isArray(value)) return []
  return value.map((item) => {
    if (item && typeof item === 'object' && !Array.isArray(item)) {
      const m = item as Record<string, unknown>
      const content = asText(m.content ?? m.parts ?? m.text ?? '')
      const role = strOrNull(m.role) ?? strOrNull(m.type) ?? 'message'
      return { role, content, cut: cutChars(content), chars: originalLength(content) }
    }
    // "…[N more of M]" list markers and plain strings.
    const content = asText(item)
    return { role: 'note', content, cut: cutChars(content), chars: originalLength(content) }
  })
}

function attemptView(raw: LlmAttempt, index: number): AttemptView {
  const rawOutput = typeof raw.raw_output === 'string' ? raw.raw_output : raw.raw_output == null ? null : asText(raw.raw_output)
  const apiError = strOrNull(raw.api_error)
  const validationError = strOrNull(raw.validation_error)
  return {
    attempt: isNum(raw.attempt) ? raw.attempt : index + 1,
    source: strOrNull(raw.source) ?? 'sdk',
    model: strOrNull(raw.model),
    durationMs: numOrNull(raw.duration_ms),
    inputTokens: numOrNull(raw.input_tokens),
    outputTokens: numOrNull(raw.output_tokens),
    cachedInputTokens: numOrNull(raw.cached_input_tokens),
    reasoningTokens: numOrNull(raw.reasoning_tokens),
    finishReason: strOrNull(raw.finish_reason),
    rawOutput,
    rawOutputCut: cutChars(rawOutput),
    apiError,
    validationError,
    usageUnknown: raw.usage_unknown === true,
    params: raw.params && typeof raw.params === 'object' ? (raw.params as Record<string, unknown>) : {},
    reaskMessages: toMessages(raw.reask_messages),
    failed: apiError !== null || validationError !== null,
  }
}

export function llmCallView(span: Span): LlmCallView | null {
  if (!isLlmCall(span)) return null
  const attrs = (span.attributes ?? {}) as LlmCallAttributes
  const inputs = span.inputs ?? {}
  const outputs = span.outputs ?? {}
  const settings: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(attrs)) {
    if (!KNOWN_ATTRS.has(key) && value !== null && value !== undefined) settings[key] = value
  }
  const attempts = Array.isArray(outputs.attempts) ? (outputs.attempts as LlmAttempt[]).map(attemptView) : []
  const messages = toMessages(inputs.messages)
  const lastGood = attempts.toReversed().find((a) => !a.failed && a.rawOutput !== null)
  const cut =
    messages.reduce((n, m) => n + m.cut, 0) +
    attempts.reduce((n, a) => n + a.rawOutputCut, 0) +
    cutCharsDeep(outputs.result)
  return {
    provider: strOrNull(attrs.provider),
    model: strOrNull(attrs.model),
    modelReported: strOrNull(attrs.model_reported),
    role: strOrNull(attrs.role),
    settings,
    elapsedMs: numOrNull(attrs.llm_elapsed_ms) ?? numOrNull(span.duration_ms),
    inputTokens: num(attrs.input_tokens),
    outputTokens: num(attrs.output_tokens),
    cachedInputTokens: num(attrs.cached_input_tokens),
    cacheWriteTokens: num(attrs.cache_write_tokens),
    reasoningTokens: num(attrs.reasoning_tokens),
    totalTokens: num(attrs.total_tokens) || num(attrs.input_tokens) + num(attrs.output_tokens),
    cost: numOrNull(attrs.estimated_cost),
    priced: attrs.priced !== false,
    attemptCount: isNum(attrs.attempts) ? attrs.attempts : attempts.length,
    validationFailures: num(attrs.validation_failures),
    finishReason: strOrNull(attrs.finish_reason),
    messages,
    responseModel: strOrNull(inputs.response_model),
    attempts,
    answer: lastGood?.rawOutput ?? null,
    result: outputs.result,
    rawResponse: outputs.raw_response,
    cut,
    failed: span.status === 'error',
  }
}
