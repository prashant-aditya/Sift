/**
 * The trace contract (blueprint section 3), as the Sift backend serves it
 * under /api/v1/traces. Unknown keys pass through: every object type that a
 * backend may extend carries an index signature.
 */

export type SpanStatus = 'ok' | 'error' | 'skipped'
export type TraceStatus = 'ok' | 'error'
export type CaptureLevel = 'full' | 'summary' | 'off'

export interface SpanError {
  type: string
  message: string
  traceback?: string
}

export interface Span {
  name: string
  seq: number
  span_id: string
  parent_id: string | null
  depth: number
  started_at: string
  duration_ms: number | null
  status: SpanStatus
  inputs?: Record<string, unknown>
  outputs?: Record<string, unknown>
  attributes?: Record<string, unknown>
  error?: SpanError
  children?: Span[]
}

/** One network request inside an `llm_call` span (`outputs.attempts[]`). */
export interface LlmAttempt {
  attempt: number
  source?: 'sdk' | 'instructor' | 'caller' | string
  params?: Record<string, unknown>
  reask_messages?: unknown[]
  input_tokens?: number | null
  output_tokens?: number | null
  cached_input_tokens?: number | null
  cache_write_tokens?: number | null
  reasoning_tokens?: number | null
  finish_reason?: string | null
  raw_output?: string | null
  model?: string | null
  duration_ms?: number | null
  api_error?: string
  validation_error?: string
  usage_unknown?: boolean
  [key: string]: unknown
}

export interface LlmCallAttributes {
  provider?: string | null
  model?: string | null
  role?: string | null
  temperature?: number | null
  max_tokens?: number | null
  llm_elapsed_ms?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  cached_input_tokens?: number | null
  cache_write_tokens?: number | null
  reasoning_tokens?: number | null
  total_tokens?: number | null
  estimated_cost?: number | null
  priced?: boolean
  model_reported?: string | null
  attempts?: number | null
  validation_failures?: number | null
  finish_reason?: string | null
  [key: string]: unknown
}

export interface Summary {
  llm_calls: number
  llm_ms: number
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  reasoning_tokens: number
  estimated_cost_usd: number
  unpriced_calls: number
  /** Service facts from set_summary(): Sift adds depth, sources_used, ... */
  [key: string]: unknown
}

export interface LlmUsageGroup {
  step: string
  role: string | null
  provider: string | null
  model: string | null
  temperature: number | null
  max_tokens: number | null
  effort: string | null
  calls: number
  errors: number
  unpriced_calls: number
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  cache_write_tokens: number
  reasoning_tokens: number
  cost_usd: number
  total_ms: number
  max_ms: number
  /** 11 counters; upper edges 250 .. 128000 ms plus overflow. */
  latency_hist: number[]
}

/** Trace attributes the UI knows about. All optional; others pass through. */
export interface TraceAttributes {
  app_env?: string
  kind?: 'http' | 'celery' | 'task' | 'background' | string
  api?: string
  http_method?: string
  http_status?: number
  path?: string
  user_id?: string
  session_id?: string
  depth?: string
  query?: string
  task_name?: string
  task_id?: string
  task_state?: string
  retries?: number
  origin_trace_id?: string
  parent_trace_id?: string
  caller_trace_id?: string
  queued_tasks?: { task_name: string; task_id: string | null }[]
  /** A quick read: a page load that only read data. Kept apart from full runs. */
  light?: boolean
  [key: string]: unknown
}

export interface TraceHead extends TraceAttributes {
  trace_id: string
  correlation_id: string | null
  endpoint: string
  content_type: string
  started_at: string
  duration_ms: number | null
  status: TraceStatus
  dropped_spans: number
  span_count: number
  summary: Summary
  llm_usage: LlmUsageGroup[]
}

export interface Trace extends TraceHead {
  capture_level: CaptureLevel
  root: Span
}

export interface SlowStage {
  stage: string
  duration_ms: number
}

export interface IndexRow extends TraceHead {
  folder?: string
  storage_key?: string
  service?: string
  slowest?: SlowStage[]
}

export interface ListResponse {
  trace_dir: string
  index_file: string
  backend: string
  enabled: boolean
  capture_level: CaptureLevel
  count: number
  traces: IndexRow[]
}

export interface SearchMatch {
  where: string
  span_id: string | null
  snippet: string
}

export interface SearchResult extends IndexRow {
  match_count: number
  matches: SearchMatch[]
}

export interface SearchResponse {
  query: string
  scanned_runs: number
  truncated: boolean
  count: number
  results: SearchResult[]
}

export interface MeResponse {
  email: string | null
  name: string | null
  org_id: string | null
  via?: 'key' | 'supabase' | string
}

// ---------------------------------------------------------------------------
// Price Tracer
// ---------------------------------------------------------------------------

export type Bucket = 'hour' | 'day'

export interface CostKpis {
  runs: number
  runs_with_llm: number
  failed_runs: number
  llm_calls: number
  errors: number
  unpriced_calls: number
  cost_usd: number
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  reasoning_tokens: number
  llm_ms: number
  avg_cost_per_run: number
  avg_ms_per_call: number | null
  p95_ms: number | null
  cache_ratio: number
}

/** Shared by by_model and by_step rows. */
export interface CostGroupRow {
  calls: number
  errors: number
  unpriced_calls: number
  input_tokens: number
  output_tokens: number
  cached_input_tokens: number
  cache_write_tokens: number
  reasoning_tokens: number
  cost_usd: number
  share: number
  avg_ms: number | null
  p95_ms: number | null
  avg_cost_per_call: number | null
}

export interface ModelCostRow extends CostGroupRow {
  provider: string
  model: string
}

export interface StepCostRow extends CostGroupRow {
  step: string
  models: string[]
}

export interface ApiCostRow {
  api: string
  content_type: string
  runs: number
  failed_runs: number
  llm_calls: number
  cost_usd: number
  avg_cost: number
  avg_duration_ms: number
}

export interface StepConfigRow {
  step: string
  role: string | null
  provider: string | null
  model: string | null
  temperature: number | null
  max_tokens: number | null
  effort: string | null
  calls: number
  errors: number
  unpriced_calls: number
  cost_usd: number
  avg_input_tokens: number
  avg_output_tokens: number
  avg_ms: number
  p95_ms: number | null
}

export interface TopRun {
  trace_id: string
  endpoint: string
  content_type: string
  started_at: string
  duration_ms: number | null
  status: TraceStatus
  cost_usd: number
  llm_calls: number
  input_tokens: number
  output_tokens: number
  origin_trace_id: string | null
  /** Run attributes the backend copies on when present (Sift: query, session_id, user_id). */
  query?: string | null
  session_id?: string | null
  user_id?: string | null
}

export interface CostReport {
  scanned_runs: number
  storage: string
  range: { from: string; to: string; bucket: Bucket }
  kpis: CostKpis
  timeseries: {
    buckets: string[]
    series: { model: string; values: number[] }[]
    calls: number[]
    runs: number[]
  }
  by_model: ModelCostRow[]
  by_step: StepCostRow[]
  matrix: { steps: string[]; models: string[]; cells: (number | null)[][] }
  by_api: ApiCostRow[]
  step_config: StepConfigRow[]
  top_runs: TopRun[]
  filters: { content_types: string[]; models: string[]; providers: string[] }
}

export interface ModelPrice {
  provider: string
  input: number
  output: number
  cached_input: number | null
  cache_write: number | null
  long_context_above: number | null
  long_input: number | null
  long_output: number | null
  long_cached_input: number | null
  self_hosted: boolean
  free_tier: boolean
  note: string
}

export interface RateCardRow extends ModelPrice {
  model: string
  override: boolean
  upcoming: (ModelPrice & { effective: string })[]
}

export interface RateCardResponse {
  verified_on: string
  rows: RateCardRow[]
  unpriced_models: { provider: string; model: string; calls: number }[]
}
