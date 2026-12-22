import { describe, expect, it } from 'vitest'
import { SIFT } from '../config/services.ts'
import { at, row } from '../test/builders.ts'
import {
  EMPTY_FILTER,
  chainId,
  filterFromParams,
  filterGroups,
  filterRuns,
  filterToParams,
  groupChains,
  isTaskRow,
} from './runFilters.ts'

const request = row({ trace_id: 'r1', query: 'What is Python?', started_at: at(0), session_id: 'sess-1234' })
const search = row({
  trace_id: 't1',
  kind: 'celery',
  task_name: 'workers.tasks.search_source',
  content_type: 'source_search',
  origin_trace_id: 'r1',
  parent_trace_id: 'r1',
  started_at: at(100),
  summary: { ...request.summary, source: 'arxiv' },
})
const ingest = row({
  trace_id: 't2',
  kind: 'celery',
  task_name: 'workers.callbacks.process_results',
  content_type: 'ingestion',
  origin_trace_id: 'r1',
  parent_trace_id: 't1',
  started_at: at(200),
  status: 'error',
})
const other = row({ trace_id: 'r2', query: 'Rust vs Go', started_at: at(5000) })
const orphan = row({ trace_id: 't9', kind: 'celery', task_name: 'workers.tasks.refresh_research', origin_trace_id: 'gone', started_at: at(9000) })

const rows = [other, ingest, search, request, orphan]

describe('filters', () => {
  it('knows task rows', () => {
    expect(isTaskRow(search)).toBe(true)
    expect(isTaskRow(request)).toBe(false)
  })

  it('matches every word against titles, ids and facts', () => {
    expect(filterRuns(rows, { ...EMPTY_FILTER, text: 'python' }, SIFT).map((r) => r.trace_id)).toEqual(['r1'])
    expect(filterRuns(rows, { ...EMPTY_FILTER, text: 'search_source arxiv' }, SIFT).map((r) => r.trace_id)).toEqual(['t1'])
    expect(filterRuns(rows, { ...EMPTY_FILTER, text: 'sess-12' }, SIFT).map((r) => r.trace_id)).toEqual(['r1'])
  })

  it('filters by type, status and tasks', () => {
    expect(filterRuns(rows, { ...EMPTY_FILTER, contentType: 'ingestion' }, SIFT)).toEqual([ingest])
    expect(filterRuns(rows, { ...EMPTY_FILTER, status: 'error' }, SIFT)).toEqual([ingest])
    expect(filterRuns(rows, { ...EMPTY_FILTER, hideTasks: true }, SIFT).map((r) => r.trace_id)).toEqual(['r2', 'r1'])
  })

  it('leaves quick reads out until they are asked for', () => {
    const read = row({ trace_id: 'n1', content_type: 'notifications', light: true })
    const ids = (f: Partial<typeof EMPTY_FILTER>) => filterRuns([request, read], { ...EMPTY_FILTER, ...f }, SIFT).map((r) => r.trace_id)
    expect(ids({})).toEqual(['r1'])
    expect(ids({ reads: true })).toEqual(['r1', 'n1'])
    expect(ids({ contentType: 'notifications' })).toEqual(['n1'])
  })

  it('round-trips through hash params', () => {
    const f = { text: 'abc', contentType: 'research', status: 'error' as const, hideTasks: true, reads: true }
    expect(filterFromParams(filterToParams(f))).toEqual(f)
    expect(filterToParams(EMPTY_FILTER)).toEqual({})
    expect(filterFromParams({ status: 'weird' }).status).toBe('all')
  })
})

describe('chains', () => {
  it('groups a request with every task it caused, newest chain first', () => {
    const groups = groupChains(rows)
    expect(groups.map((g) => g.id)).toEqual(['gone', 'r2', 'r1'])
    const chain = groups[2]
    expect(chain.head).toBe(request)
    expect(chain.members.map((m) => m.trace_id)).toEqual(['t1', 't2'])
    expect(chain.status).toBe('error')
    expect(chain.cost).toBeCloseTo(0.003)
    expect(chainId(ingest)).toBe('r1')
  })

  it('marks chains whose first run is not loaded', () => {
    const g = groupChains(rows).find((x) => x.id === 'gone')!
    expect(g.headMissing).toBe(true)
    expect(g.head).toBe(orphan)
  })

  it('keeps a chain when any member matches, and hides task-only chains on request', () => {
    const groups = groupChains(rows)
    expect(filterGroups(groups, { ...EMPTY_FILTER, text: 'process_results' }, SIFT).map((g) => g.id)).toEqual(['r1'])
    // A chain whose head is missing still shows: its request may be older.
    expect(filterGroups(groups, { ...EMPTY_FILTER, hideTasks: true }, SIFT).map((g) => g.id)).toEqual(['gone', 'r2', 'r1'])
    const lone = groupChains([search])
    expect(lone[0].headMissing).toBe(true)
  })
})
