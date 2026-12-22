/** Server-renders each screen with real fixtures: no crash, the right text. */
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import type { CostReport, IndexRow, RateCardResponse, Trace } from '../api/types.ts'
import { SignIn } from '../auth/SignIn.tsx'
import { SIFT } from '../config/services.ts'
import { PriceDashboard, RateCard } from '../price/PricePage.tsx'
import { ComparisonView } from '../traces/ComparePage.tsx'
import { compareTraces } from '../traces/compare.ts'
import { EMPTY_FILTER } from '../traces/runFilters.ts'
import { RunsList } from '../traces/RunsPage.tsx'
import { SpanInspector } from '../traces/SpanInspector.tsx'
import { TraceView } from '../traces/TracePage.tsx'
import type { FlatSpan } from '../traces/tree.ts'
import { llmCalls } from '../traces/llmStats.ts'
import costsFixture from './fixtures/sift-costs.json'
import rowsFixture from './fixtures/sift-index-rows.json'
import rateFixture from './fixtures/sift-rate-card.json'
import traceFixture from './fixtures/sift-research.trace.json'

const doc = traceFixture as unknown as Trace
const rows = rowsFixture as unknown as IndexRow[]
const noop = () => {}

describe('render', () => {
  it('trace view: header, insights, waterfall and the selected LLM call', () => {
    const synthCall = llmCalls(doc.root).find((c) => c.view.role === 'synthesis')!
    const html = renderToStaticMarkup(
      <TraceView svc={SIFT} doc={doc} linked={null} selectedId={synthCall.span.span_id} tab="steps" onSelect={noop} onTab={noop} />,
    )
    expect(html).toContain('What is Python?')
    expect(html).toContain('POST /research')
    expect(html).toContain('decompose_query')
    expect(html).toContain('llm_call · synthesis · gemini-2.5-flash')
    // The inspector shows the prompt and the answer of the selected call.
    expect(html).toContain('Python is a language [1].')
    // Long system prompts start collapsed; the last message starts open.
    expect(html).toContain('<b>system</b> · 824 chars')
    expect(html).not.toContain('You are a research synthesis engine.')
    expect(html).toContain('Query: What is Python?')
  })

  it('trace view tabs: LLM calls and cost roll-up', () => {
    const llm = renderToStaticMarkup(<TraceView svc={SIFT} doc={doc} linked={null} selectedId={null} tab="llm" onSelect={noop} onTab={noop} />)
    expect(llm).toContain('synthesize · synthesis')
    expect(llm).toContain('2 calls')
    const usage = renderToStaticMarkup(<TraceView svc={SIFT} doc={doc} linked={null} selectedId={null} tab="usage" onSelect={noop} onTab={noop} />)
    expect(usage).toContain('temp 0.3 · max 2048')
  })

  it('step inspector lists the SQL a step ran, and says when there was more', () => {
    const span = {
      name: 'graph.full',
      seq: 1,
      span_id: 's1',
      parent_id: null,
      depth: 0,
      started_at: '2026-12-22T00:00:00.000Z',
      duration_ms: 12,
      status: 'ok' as const,
      attributes: { db_queries: 25, db_ms: 9.5, db_statements: [{ sql: 'SELECT id FROM knowledge_entities', ms: 1.2 }] },
    }
    const flat = { span, offsetMs: 0, durationMs: 12 } as unknown as FlatSpan
    const html = renderToStaticMarkup(<SpanInspector svc={SIFT} row={flat} path={[]} totalMs={12} onSelect={() => {}} />)
    expect(html).toContain('SELECT id FROM knowledge_entities')
    expect(html).toContain('The first 1 of 25')
    expect(html).not.toContain('db_statements')
  })

  it('runs list groups chains and shows Sift facts', () => {
    const html = renderToStaticMarkup(
      <RunsList svc={SIFT} rows={rows} grouped filter={EMPTY_FILTER} selected={[]} onToggle={noop} now={Date.parse(doc.started_at) + 60_000} />,
    )
    expect(html).toContain('What is Python?')
    expect(html).toContain('quick depth')
    expect(html).toContain('1 min ago')
  })

  it('price dashboard and rate card', () => {
    const html = renderToStaticMarkup(<PriceDashboard svc={SIFT} report={costsFixture as unknown as CostReport} />)
    expect(html).toContain('LLM spend')
    expect(html).toContain('$0.00043')
    expect(html).toContain('decompose_query')
    expect(html).toContain('Step × model')
    expect(html).toContain('<th>Question</th>')
    expect(html).toContain('title="What is Python?"')
    const card = renderToStaticMarkup(<RateCard card={rateFixture as unknown as RateCardResponse} />)
    expect(card).toContain('gemini-2.5-flash')
    expect(card).toContain('free tier')
  })

  it('empty price range says so', () => {
    const report = costsFixture as unknown as CostReport
    const empty = { ...report, kpis: { ...report.kpis, llm_calls: 0 } }
    expect(renderToStaticMarkup(<PriceDashboard svc={SIFT} report={empty} />)).toContain(SIFT.text.emptyPrice)
  })

  it('compare view of a run with itself', () => {
    const html = renderToStaticMarkup(<ComparisonView svc={SIFT} comparison={compareTraces(doc, doc)} onClose={noop} onSwap={noop} />)
    expect(html).toContain('Compare two runs')
    expect(html).toContain('synthesize · synthesis')
  })

  it('sign-in card offers the viewer key when no Supabase project is set', () => {
    const html = renderToStaticMarkup(<SignIn svc={SIFT} onSignedIn={noop} reason="Token has expired" />)
    expect(html).toContain('Viewer key')
    expect(html).toContain('Token has expired')
  })
})
