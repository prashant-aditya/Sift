import { describe, expect, it } from 'vitest'
import { row } from '../test/builders.ts'
import { SERVICES, SERVICE_IDS, SIFT, contentTypeLabel, isServiceId, shortEndpoint, taskShortName } from './services.ts'

describe('services', () => {
  it('registers every service id', () => {
    for (const id of SERVICE_IDS) {
      expect(isServiceId(id)).toBe(true)
      const svc = SERVICES[id]
      expect(svc.id).toBe(id)
      expect(svc.apiBase).toBeTruthy()
      expect(svc.tracePrefix.startsWith('/')).toBe(true)
      expect(svc.contentTypes.length).toBeGreaterThan(0)
      for (const text of Object.values(svc.text)) expect(text).toBeTruthy()
    }
    expect(isServiceId('chgpt')).toBe(false)
  })

  it('uses the dev proxy and the Sift viewer prefix by default', () => {
    expect(SIFT.apiBase).toBe('/svc/sift')
    expect(SIFT.tracePrefix).toBe('/api/v1/traces')
    expect(SIFT.supabase).toBeNull()
  })

  it('titles a research run by its question and a task by its name and source', () => {
    expect(SIFT.rowTitle(row({ trace_id: 'a', query: 'What is Python?' }))).toBe('What is Python?')
    const task = row({
      trace_id: 'b',
      task_name: 'workers.tasks.search_source',
      summary: { ...row({ trace_id: 'x' }).summary, source: 'arxiv' },
    })
    expect(SIFT.rowTitle(task)).toBe('search_source · arxiv')
    expect(SIFT.rowTitle(row({ trace_id: 'c' }))).toBe('POST /api/v1/research')
  })

  it('summarises Sift facts and chips', () => {
    const r = row({
      trace_id: 'a',
      http_status: 200,
      session_id: 'f6a508e4-741d-4b1e-a273-a7a73597bf6c',
      summary: { ...row({ trace_id: 'x' }).summary, depth: 'quick', sources_used: 3, citations: 2, cached: true },
    })
    expect(SIFT.rowLines(r)).toEqual(['quick depth · cached · 3 sources · 2 citations'])
    expect(SIFT.chips(r).map((c) => `${c.label}=${c.value}`)).toEqual(['HTTP=200', 'session=f6a508e4'])
  })

  it('totals database, HTTP and Redis work, leaving out what a run did not use', () => {
    const base = row({ trace_id: 'x' })
    expect(SIFT.ioFacts(base)).toEqual([])
    const r = row({ trace_id: 'a', summary: { ...base.summary, db_queries: 7, db_ms: 12, http_calls: 2, http_ms: 340 } })
    expect(SIFT.ioFacts(r)).toEqual([
      { label: 'Database queries', calls: 7, ms: 12 },
      { label: 'HTTP calls', calls: 2, ms: 340 },
    ])
  })

  it('shortens endpoints and names', () => {
    expect(shortEndpoint(SIFT, 'POST /api/v1/research/{session_id}/followup')).toBe('POST /research/{session_id}/followup')
    expect(taskShortName('workers.callbacks.process_results')).toBe('process_results')
    expect(contentTypeLabel(SIFT, 'research_refresh')).toBe('Cache refresh')
    expect(contentTypeLabel(SIFT, 'other')).toBe('other')
  })
})
