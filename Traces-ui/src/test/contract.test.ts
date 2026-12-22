/**
 * Contract test: a real Sift `_trace.json` (written by the backend's
 * end-to-end research test) goes through every rule file.
 *
 * Point it at any run folder's trace with:
 *   TRACE_FIXTURE=../Sift\ backend/Sift/backend/logs/traces/<run>/_trace.json npm test
 */
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import type { CostReport, IndexRow, RateCardResponse, Trace } from '../api/types.ts'
import { SIFT } from '../config/services.ts'
import { traceInsights } from '../traces/insights.ts'
import { LLM_CALL, llmCallView } from '../traces/llmPayload.ts'
import { llmCalls, totals } from '../traces/llmStats.ts'
import { allSpans, flatten } from '../traces/tree.ts'
import costsFixture from './fixtures/sift-costs.json'
import rowsFixture from './fixtures/sift-index-rows.json'
import rateFixture from './fixtures/sift-rate-card.json'
import traceFixture from './fixtures/sift-research.trace.json'

const fixturePath = process.env.TRACE_FIXTURE
const doc: Trace = fixturePath
  ? (JSON.parse(readFileSync(resolve(fixturePath), 'utf8')) as Trace)
  : (traceFixture as unknown as Trace)

const TRACE_ID = /^[0-9a-f]{32}$/
const SPAN_ID = /^[0-9a-f]{12}$/
const ISO_MS_Z = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/

describe(`trace contract (${fixturePath ?? 'bundled Sift research fixture'})`, () => {
  it('has the document head', () => {
    expect(doc.trace_id).toMatch(TRACE_ID)
    expect(doc.started_at).toMatch(ISO_MS_Z)
    expect(['ok', 'error']).toContain(doc.status)
    expect(['full', 'summary', 'off']).toContain(doc.capture_level)
    expect(typeof doc.summary.estimated_cost_usd).toBe('number')
    expect(doc.span_count).toBe(allSpans(doc.root).length + 0)
    for (const g of doc.llm_usage) expect(g.latency_hist).toHaveLength(11)
  })

  it('has well-formed spans', () => {
    const spans = allSpans(doc.root)
    expect(doc.root.parent_id).toBeNull()
    for (const s of spans) {
      expect(s.span_id).toMatch(SPAN_ID)
      expect(s.started_at).toMatch(ISO_MS_Z)
      expect(['ok', 'error', 'skipped']).toContain(s.status)
      // Empty containers are left out.
      const empty = (['inputs', 'outputs', 'attributes', 'children'] as const).filter(
        (key) => s[key] !== undefined && Object.keys(s[key] as object).length === 0,
      )
      expect(empty).toEqual([])
    }
    const seqs = spans.map((s) => s.seq)
    expect(new Set(seqs).size).toBe(seqs.length)
  })

  it('has llm_call spans the UI can read, matching the summary', () => {
    const calls = llmCalls(doc.root)
    expect(calls.length).toBe(doc.summary.llm_calls)
    for (const c of calls) {
      expect(c.span.name).toBe(LLM_CALL)
      const attrs = c.span.attributes!
      for (const key of ['provider', 'model', 'role', 'input_tokens', 'output_tokens', 'estimated_cost', 'priced', 'llm_elapsed_ms']) {
        expect(attrs).toHaveProperty(key)
      }
      const view = llmCallView(c.span)!
      expect(view.attempts.length).toBeGreaterThan(0)
      // Prompts are kept only at capture level "full".
      expect(view.messages.length > 0).toBe(doc.capture_level === 'full')
    }
    const t = totals(calls)
    expect(t.inputTokens).toBe(doc.summary.input_tokens)
    expect(t.outputTokens).toBe(doc.summary.output_tokens)
    expect(t.cost).toBeCloseTo(doc.summary.estimated_cost_usd, 6)
  })

  it('lays out and explains without throwing', () => {
    expect(flatten(doc.root).length).toBe(allSpans(doc.root).length)
    expect(Array.isArray(traceInsights(doc))).toBe(true)
    expect(SIFT.rowTitle(doc)).toBeTruthy()
  })
})

describe('bundled Sift fixtures', () => {
  it('index rows are the trace minus root and capture level', () => {
    const rows = rowsFixture as unknown as IndexRow[]
    const r = rows.find((x) => x.trace_id === (traceFixture as unknown as Trace).trace_id)!
    expect(r).toBeDefined()
    expect(r).not.toHaveProperty('root')
    expect(r).not.toHaveProperty('capture_level')
    expect(r.folder).toMatch(/^\d{8}T\d{6}_research_[0-9a-f]{8}$/)
    expect(r.slowest!.length).toBeLessThanOrEqual(5)
    expect(r.query).toBe('What is Python?')
  })

  it('cost report and rate card have the keys the Price Tracer reads', () => {
    const report = costsFixture as unknown as CostReport
    expect(Object.keys(report).toSorted()).toEqual([
      'by_api',
      'by_model',
      'by_step',
      'filters',
      'kpis',
      'matrix',
      'range',
      'scanned_runs',
      'step_config',
      'storage',
      'timeseries',
      'top_runs',
    ])
    expect(report.matrix.cells.length).toBe(report.matrix.steps.length)
    for (const s of report.timeseries.series) expect(s.values).toHaveLength(report.timeseries.buckets.length)
    const card = rateFixture as unknown as RateCardResponse
    expect(card.rows.some((r) => r.model === 'gemini-2.5-flash')).toBe(true)
    expect(card.rows.find((r) => r.model === 'nvidia/*')?.free_tier).toBe(true)
  })
})
