/**
 * Everything that differs per backend lives here. Adding a service means a
 * new ServiceId, a ServiceConfig, an entry in SERVICES, and a /svc/<id> proxy
 * entry in vite.config.ts (see README.md).
 */
import type { IndexRow, TopRun } from '../api/types.ts'

export type ServiceId = 'sift'

export const SERVICE_IDS: readonly ServiceId[] = ['sift']

export function isServiceId(value: unknown): value is ServiceId {
  return typeof value === 'string' && (SERVICE_IDS as readonly string[]).includes(value)
}

export interface ContentType {
  id: string
  label: string
  /** "request": started by an API call. "task": a queued background job. */
  kind: 'request' | 'task'
}

export interface Chip {
  label: string
  value: string
  /** Full value for the tooltip when `value` is shortened. */
  title?: string
}

export interface RowVerdict {
  tone: 'good' | 'bad' | 'neutral'
  label: string
}

/** Calls to something outside the code: how many and how long in total. */
export interface IoFact {
  label: string
  calls: number
  ms: number
}

export interface TopRunColumn {
  label: string
  value: (run: TopRun) => string
}

export interface ServiceConfig {
  id: ServiceId
  /** Short name in the service switch. */
  label: string
  /** Page heading. */
  title: string
  /** Prefix that reaches the backend: the dev proxy, or a direct URL. */
  apiBase: string
  /** Where the viewer routes live on the backend. */
  tracePrefix: string
  /** Stripped from endpoints in list lines ("POST /api/v1/research" -> "POST /research"). */
  pathPrefix: string
  text: {
    emptyTraces: string
    emptyPrice: string
    requestPlaceholder: string
    requestTitle: string
    searchTitle: string
  }
  contentTypes: ContentType[]
  /** Whether rows carry a pass/fail verdict worth a column. */
  hasVerdicts: boolean
  rowTitle: (row: IndexRow) => string
  rowVerdict: (row: IndexRow) => RowVerdict | null
  /** Secondary lines under the title. */
  rowLines: (row: IndexRow) => string[]
  /** Small facts shown as chips on list rows and the trace header. */
  chips: (row: IndexRow) => Chip[]
  /** Database, HTTP and Redis totals shown in the trace header. */
  ioFacts: (row: IndexRow) => IoFact[]
  topRunColumns: TopRunColumn[]
  /** Background tasks queued from a run are linked by origin/parent trace id. */
  taskLinking: boolean
  /** Supabase project for "sign in with an account"; null = key only. */
  supabase: { url: string; anonKey: string } | null
}

function env(name: string): string {
  const value = (import.meta.env as Record<string, string | undefined>)[name]
  return typeof value === 'string' ? value.trim() : ''
}

export function shortId(id: unknown, length = 8): string {
  return typeof id === 'string' ? id.slice(0, length) : ''
}

function str(value: unknown): string {
  if (value === null || value === undefined) return ''
  return typeof value === 'string' ? value : String(value)
}

/** "workers.tasks.search_source" -> "search_source". */
export function taskShortName(name: unknown): string {
  const text = str(name)
  return text.includes('.') ? text.slice(text.lastIndexOf('.') + 1) : text
}

function siftTitle(row: IndexRow): string {
  const query = str(row.query).trim()
  if (query) return query
  if (row.task_name) {
    const source = str(row.summary?.source)
    const name = taskShortName(row.task_name)
    return source ? `${name} · ${source}` : name
  }
  return row.endpoint
}

function siftLines(row: IndexRow): string[] {
  const s = row.summary ?? ({} as IndexRow['summary'])
  const facts: string[] = []
  if (s.depth) facts.push(`${str(s.depth)} depth`)
  if (s.cached === true) facts.push(s.stale === true ? 'cached (stale)' : 'cached')
  if (typeof s.sub_queries === 'number') facts.push(`${s.sub_queries} sub-queries`)
  if (typeof s.sources_used === 'number') facts.push(`${s.sources_used} sources`)
  if (typeof s.results === 'number') facts.push(`${s.results} results`)
  if (typeof s.chunks === 'number') facts.push(`${s.chunks} chunks`)
  if (typeof s.citations === 'number') facts.push(`${s.citations} citations`)
  if (typeof s.entities === 'number') facts.push(`${s.entities} entities`)
  if (typeof s.topics === 'number') facts.push(`${s.completed ?? 0} of ${s.topics} topics`)
  if (typeof s.new === 'number') facts.push(`${s.new} new suggestions`)
  if (typeof s.source_errors === 'number' && s.source_errors > 0)
    facts.push(`${s.source_errors} source errors`)
  if (s.no_sources === true) facts.push('no sources found')
  if (typeof s.error === 'string' && s.error) facts.push(`error: ${s.error}`)
  return facts.length ? [facts.join(' · ')] : []
}

function siftChips(row: IndexRow): Chip[] {
  const chips: Chip[] = []
  if (row.http_status !== undefined) chips.push({ label: 'HTTP', value: str(row.http_status) })
  if (row.task_state) chips.push({ label: 'state', value: str(row.task_state) })
  if (row.session_id)
    chips.push({ label: 'session', value: shortId(row.session_id), title: str(row.session_id) })
  if (row.user_id) chips.push({ label: 'user', value: shortId(row.user_id), title: str(row.user_id) })
  if (typeof row.retries === 'number' && row.retries > 0)
    chips.push({ label: 'retries', value: str(row.retries) })
  return chips
}

const IO_KINDS = [
  { label: 'Database queries', calls: 'db_queries', ms: 'db_ms' },
  { label: 'HTTP calls', calls: 'http_calls', ms: 'http_ms' },
  { label: 'Redis commands', calls: 'redis_calls', ms: 'redis_ms' },
] as const

function siftIo(row: IndexRow): IoFact[] {
  const s: Record<string, unknown> = { ...row.summary }
  return IO_KINDS.flatMap(({ label, calls, ms }) => {
    const n = s[calls]
    return typeof n === 'number' && n > 0 ? [{ label, calls: n, ms: Number(s[ms] ?? 0) }] : []
  })
}

export const SIFT: ServiceConfig = {
  id: 'sift',
  label: 'Sift',
  title: 'Sift traces',
  apiBase: env('VITE_SIFT_API_BASE') || '/svc/sift',
  tracePrefix: '/api/v1/traces',
  pathPrefix: '/api/v1',
  text: {
    emptyTraces:
      'No saved runs yet. Start the backend with APP_ENV=development and run a research query.',
    emptyPrice: 'No LLM calls in this range.',
    requestPlaceholder: 'Filter by question, endpoint, task, session or trace id',
    requestTitle: 'Research question or task',
    searchTitle: 'Search inside prompts, answers and step data of recent runs',
  },
  contentTypes: [
    { id: 'research', label: 'Research', kind: 'request' },
    { id: 'research_followup', label: 'Follow-up', kind: 'request' },
    { id: 'research_suggestion', label: 'Suggested research', kind: 'request' },
    { id: 'scheduled_research', label: 'Scheduled research', kind: 'task' },
    { id: 'source_search', label: 'Source search', kind: 'task' },
    { id: 'ingestion', label: 'Ingestion', kind: 'task' },
    { id: 'agent_specialist', label: 'Specialist agent', kind: 'task' },
    { id: 'knowledge_update', label: 'Knowledge update', kind: 'task' },
    { id: 'proactive_analysis', label: 'Suggestion analysis', kind: 'task' },
    { id: 'research_refresh', label: 'Cache refresh', kind: 'task' },
    { id: 'knowledge_recall', label: 'Knowledge recall', kind: 'request' },
    { id: 'knowledge', label: 'Knowledge graph', kind: 'request' },
    { id: 'export', label: 'Export', kind: 'request' },
    { id: 'schedules', label: 'Schedules', kind: 'request' },
    { id: 'suggestions', label: 'Suggestions', kind: 'request' },
    { id: 'sessions', label: 'Sessions', kind: 'request' },
    { id: 'sharing', label: 'Sharing', kind: 'request' },
    { id: 'notifications', label: 'Notifications', kind: 'request' },
    { id: 'analytics', label: 'Dashboard', kind: 'request' },
    { id: 'sources', label: 'Source list', kind: 'request' },
  ],
  hasVerdicts: false,
  rowTitle: siftTitle,
  rowVerdict: () => null,
  rowLines: siftLines,
  chips: siftChips,
  ioFacts: siftIo,
  // Extra columns for the Price Tracer's top runs (endpoint, cost and tokens
  // are always shown). Sift's cost report copies the question onto each entry.
  topRunColumns: [{ label: 'Question', value: (run) => run.query ?? '' }],
  taskLinking: true,
  supabase:
    env('VITE_SUPABASE_URL') && env('VITE_SUPABASE_ANON_KEY')
      ? { url: env('VITE_SUPABASE_URL').replace(/\/+$/, ''), anonKey: env('VITE_SUPABASE_ANON_KEY') }
      : null,
}

export const SERVICES: Record<ServiceId, ServiceConfig> = {
  sift: SIFT,
}

export const DEFAULT_SERVICE: ServiceId = 'sift'

export function contentTypeLabel(svc: ServiceConfig, id: string): string {
  return svc.contentTypes.find((c) => c.id === id)?.label ?? id
}

/** "POST /api/v1/research" -> "POST /research". */
export function shortEndpoint(svc: ServiceConfig, endpoint: string): string {
  const prefix = svc.pathPrefix
  if (!prefix) return endpoint
  return endpoint.replace(` ${prefix}/`, ' /').replace(new RegExp(`^${prefix}/`), '/')
}
