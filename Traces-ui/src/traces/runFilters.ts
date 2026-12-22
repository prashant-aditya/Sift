/**
 * Filtering and grouping the runs list. A "chain" is a request and every
 * task it queued (directly or through other tasks), joined by
 * origin_trace_id. Pure functions.
 */
import type { IndexRow } from '../api/types.ts'
import type { ServiceConfig } from '../config/services.ts'

export type StatusFilter = 'all' | 'ok' | 'error'

export interface RunFilter {
  text: string
  contentType: string
  status: StatusFilter
  /** Hide background task runs (they still show inside their chain). */
  hideTasks: boolean
  /** Also show quick reads: page loads that only read data. */
  reads: boolean
}

export const EMPTY_FILTER: RunFilter = { text: '', contentType: '', status: 'all', hideTasks: false, reads: false }

const TASK_KINDS = new Set(['celery', 'task', 'background'])

export function isTaskRow(row: IndexRow): boolean {
  return TASK_KINDS.has(String(row.kind ?? '')) || Boolean(row.task_name)
}

/** Every text a filter string can match: ids, endpoint, question, task, session. */
export function haystack(row: IndexRow, svc: ServiceConfig): string {
  const parts = [
    row.trace_id,
    row.endpoint,
    row.content_type,
    row.correlation_id,
    row.origin_trace_id,
    row.parent_trace_id,
    row.task_name,
    row.task_id,
    row.session_id,
    row.user_id,
    row.folder,
    svc.rowTitle(row),
    ...svc.rowLines(row),
  ]
  return parts
    .filter((p) => typeof p === 'string' && p)
    .join('\n')
    .toLowerCase()
}

/** Quick reads stay out of the list until asked for, or until their type is picked. */
export function hidesReads(filter: RunFilter): boolean {
  return !filter.reads && !filter.contentType
}

export function matchesFilter(row: IndexRow, filter: RunFilter, svc: ServiceConfig): boolean {
  if (filter.contentType && row.content_type !== filter.contentType) return false
  if (filter.status !== 'all' && row.status !== filter.status) return false
  if (filter.hideTasks && isTaskRow(row)) return false
  if (row.light === true && hidesReads(filter)) return false
  const words = filter.text.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return true
  const text = haystack(row, svc)
  return words.every((w) => text.includes(w))
}

export function filterRuns(rows: IndexRow[], filter: RunFilter, svc: ServiceConfig): IndexRow[] {
  return rows.filter((row) => matchesFilter(row, filter, svc))
}

/** The id a run's chain is known by: its origin, else itself. */
export function chainId(row: IndexRow): string {
  return (typeof row.origin_trace_id === 'string' && row.origin_trace_id) || row.trace_id
}

export interface RunGroup {
  id: string
  /** The run that started the chain, when it is in the list. */
  head: IndexRow
  /** Other runs of the chain, oldest first. */
  members: IndexRow[]
  cost: number
  status: 'ok' | 'error'
  /** True when the chain's first run is not in the loaded rows. */
  headMissing: boolean
}

function cost(row: IndexRow): number {
  const c = row.summary?.estimated_cost_usd
  return typeof c === 'number' ? c : 0
}

/**
 * Groups rows by chain, newest chain first. Within a chain the head is the
 * run whose trace_id is the chain id, else the oldest run.
 */
export function groupChains(rows: IndexRow[]): RunGroup[] {
  const byChain = new Map<string, IndexRow[]>()
  for (const row of rows) {
    const id = chainId(row)
    const list = byChain.get(id)
    if (list) list.push(row)
    else byChain.set(id, [row])
  }
  const groups: RunGroup[] = []
  for (const [id, list] of byChain) {
    const sorted = list.toSorted((a, b) => a.started_at.localeCompare(b.started_at))
    const headIndex = sorted.findIndex((r) => r.trace_id === id)
    const head = headIndex >= 0 ? sorted[headIndex] : sorted[0]
    const members = sorted.filter((r) => r !== head)
    groups.push({
      id,
      head,
      members,
      cost: sorted.reduce((n, r) => n + cost(r), 0),
      status: sorted.some((r) => r.status === 'error') ? 'error' : 'ok',
      headMissing: headIndex < 0,
    })
  }
  const latest = (g: RunGroup) =>
    [g.head, ...g.members].reduce((max, r) => (r.started_at > max ? r.started_at : max), '')
  return groups.toSorted((a, b) => latest(b).localeCompare(latest(a)))
}

/** Chains that still match a filter: a group stays if any member matches. */
export function filterGroups(groups: RunGroup[], filter: RunFilter, svc: ServiceConfig): RunGroup[] {
  const { hideTasks, ...rest } = filter
  const loose: RunFilter = { ...rest, hideTasks: false }
  return groups
    .filter((g) => [g.head, ...g.members].some((r) => matchesFilter(r, loose, svc)))
    .filter((g) => !hideTasks || !isTaskRow(g.head) || g.headMissing)
}

/** Filter <-> hash params. */
export function filterFromParams(params: Record<string, string>): RunFilter {
  const status = params.status === 'ok' || params.status === 'error' ? params.status : 'all'
  return {
    text: params.q ?? '',
    contentType: params.type ?? '',
    status,
    hideTasks: params.tasks === 'hide',
    reads: params.reads === 'show',
  }
}

export function filterToParams(filter: RunFilter): Record<string, string> {
  const out: Record<string, string> = {}
  if (filter.text) out.q = filter.text
  if (filter.contentType) out.type = filter.contentType
  if (filter.status !== 'all') out.status = filter.status
  if (filter.hideTasks) out.tasks = 'hide'
  if (filter.reads) out.reads = 'show'
  return out
}
