import { useMemo, useRef, useState, type MouseEvent } from 'react'
import { saveBlob } from '../api/client.ts'
import type { IndexRow, SearchResult } from '../api/types.ts'
import { useApp } from '../auth/context.ts'
import { ErrorNotice, errorText } from '../components/ErrorNotice.tsx'
import { Chip, Empty, Icon, Notice, Spinner, StatusBadge } from '../components/ui.tsx'
import { contentTypeLabel, shortEndpoint, taskShortName, type ServiceConfig } from '../config/services.ts'
import { formatCost, formatDateTime, formatInt, formatMs, plural, relativeTime } from '../lib/format.ts'
import { useAsync, useRoute } from '../lib/hooks.ts'
import { parseHash, traceHref } from '../lib/router.ts'
import {
  filterFromParams,
  filterGroups,
  filterRuns,
  filterToParams,
  groupChains,
  hidesReads,
  isTaskRow,
  type RunFilter,
  type RunGroup,
} from './runFilters.ts'

const LIMITS = [50, 100, 200]

function isSearchResult(row: IndexRow | SearchResult): row is SearchResult {
  return Array.isArray((row as SearchResult).matches)
}

/** Highlights every case-insensitive occurrence of `q` in `text`. */
export function Highlight({ text, q }: { text: string; q: string }) {
  const needle = q.trim().toLowerCase()
  if (!needle) return <>{text}</>
  const parts: { text: string; hit: boolean }[] = []
  const lower = text.toLowerCase()
  let at = 0
  while (at < text.length) {
    const next = lower.indexOf(needle, at)
    if (next < 0) {
      parts.push({ text: text.slice(at), hit: false })
      break
    }
    if (next > at) parts.push({ text: text.slice(at, next), hit: false })
    parts.push({ text: text.slice(next, next + needle.length), hit: true })
    at = next + needle.length
  }
  return <>{parts.map((p, i) => (p.hit ? <mark key={i}>{p.text}</mark> : <span key={i}>{p.text}</span>))}</>
}

function RunRow({
  row,
  svc,
  member = false,
  selected,
  onToggle,
  search,
  now,
}: {
  row: IndexRow | SearchResult
  svc: ServiceConfig
  member?: boolean
  selected: boolean
  onToggle: (id: string) => void
  search?: string
  now: number
}) {
  const href = traceHref(svc.id, row.trace_id)
  const s = row.summary ?? ({} as IndexRow['summary'])
  const task = isTaskRow(row)
  const found = isSearchResult(row) ? row : null
  const matches = found?.matches ?? []
  const verdict = svc.hasVerdicts ? svc.rowVerdict(row) : null
  const go = (e: MouseEvent) => {
    const target = e.target as HTMLElement
    if (target.closest('a, button, input, label')) return
    window.location.hash = href
  }
  return (
    <div className={`run${member ? ' member' : ''}`} onClick={go} role="row">
      <span role="cell">
        <input
          type="checkbox"
          aria-label={`Select ${row.trace_id.slice(0, 8)} to compare`}
          checked={selected}
          onChange={() => onToggle(row.trace_id)}
        />
      </span>
      <div role="cell" style={{ minWidth: 0 }}>
        <div className="run-title">
          <a href={href} style={{ textDecoration: 'none' }}>
            {svc.rowTitle(row)}
          </a>
        </div>
        <div className="run-sub">
          <StatusBadge status={row.status} label={row.status === 'error' ? 'failed' : 'ok'} />
          {task ? (
            <span className="chip chip-task">task · {taskShortName(row.task_name) || row.endpoint}</span>
          ) : (
            <span className="mono">{shortEndpoint(svc, row.endpoint)}</span>
          )}
          <span className="chip">{contentTypeLabel(svc, row.content_type)}</span>
          {row.light ? <span className="chip">quick read</span> : null}
          {verdict ? <span className={`chip ${verdict.tone === 'bad' ? 'chip-error' : ''}`}>{verdict.label}</span> : null}
          {svc.chips(row).map((c) => (
            <Chip key={c.label} chip={c} />
          ))}
          {typeof s.unpriced_calls === 'number' && s.unpriced_calls > 0 ? (
            <span className="chip chip-warn">{plural(s.unpriced_calls, 'unpriced call')}</span>
          ) : null}
          {row.dropped_spans > 0 ? <span className="chip chip-warn">{plural(row.dropped_spans, 'dropped step')}</span> : null}
        </div>
        {svc.rowLines(row).map((line) => (
          <div key={line} className="run-sub">
            {line}
          </div>
        ))}
        {matches.slice(0, 3).map((m, i) => (
          <div className="match" key={i}>
            <div className="faint" style={{ fontSize: 11.5 }}>
              {m.where}
            </div>
            <div className="mono" style={{ fontSize: 12 }}>
              <Highlight text={m.snippet} q={search ?? ''} />
            </div>
          </div>
        ))}
        {found && found.match_count > 3 ? (
          <div className="run-sub">+{found.match_count - 3} more matches in this run</div>
        ) : null}
      </div>
      <div className="run-col" role="cell" title={formatDateTime(row.started_at)}>
        {relativeTime(row.started_at, now)}
        <small>{formatDateTime(row.started_at, false)}</small>
      </div>
      <div className="run-col" role="cell">
        {formatMs(row.duration_ms)}
        <small>{plural(row.span_count, 'step')}</small>
      </div>
      <div className="run-col" role="cell">
        {formatInt(s.llm_calls ?? 0)}
        <small>{formatInt((s.input_tokens ?? 0) + (s.output_tokens ?? 0))} tok</small>
      </div>
      <div className="run-col" role="cell">
        {formatCost(s.estimated_cost_usd ?? 0)}
      </div>
    </div>
  )
}

export function RunsList({
  svc,
  rows,
  grouped,
  filter,
  selected,
  onToggle,
  search,
  now,
}: {
  svc: ServiceConfig
  rows: (IndexRow | SearchResult)[]
  grouped: boolean
  filter: RunFilter
  selected: string[]
  onToggle: (id: string) => void
  search?: string
  /** Relative times are measured from here (when the rows arrived). */
  now: number
}) {
  const content = useMemo(() => {
    if (!grouped) return { groups: null as RunGroup[] | null, flat: filterRuns(rows, filter, svc) }
    return { groups: filterGroups(groupChains(rows), filter, svc), flat: null }
  }, [rows, grouped, filter, svc])
  const count = content.groups ? content.groups.length : content.flat!.length
  if (!count) return null
  return (
    <div className="card runs" role="table" aria-label="Runs">
      <div className="runs-head" role="row">
        <span role="columnheader">
          <span className="sr-only">Compare</span>
        </span>
        <span role="columnheader">{svc.text.requestTitle}</span>
        <span role="columnheader">Started</span>
        <span role="columnheader">Duration</span>
        <span role="columnheader">LLM calls</span>
        <span role="columnheader">Cost</span>
      </div>
      {content.groups
        ? content.groups.map((g) => (
            <div key={g.id} role="rowgroup">
              {g.headMissing ? (
                <div className="run-sub" style={{ padding: '8px 16px 0' }}>
                  Chain started by{' '}
                  <a className="mono" href={traceHref(svc.id, g.id)}>
                    {g.id.slice(0, 8)}
                  </a>{' '}
                  (not in this list)
                </div>
              ) : null}
              <RunRow row={g.head} svc={svc} selected={selected.includes(g.head.trace_id)} onToggle={onToggle} search={search} now={now} />
              {g.members.map((m) => (
                <RunRow
                  key={m.trace_id}
                  row={m}
                  svc={svc}
                  member
                  selected={selected.includes(m.trace_id)}
                  onToggle={onToggle}
                  search={search}
                  now={now}
                />
              ))}
            </div>
          ))
        : content.flat!.map((r) => (
            <RunRow key={r.trace_id} row={r} svc={svc} selected={selected.includes(r.trace_id)} onToggle={onToggle} search={search} now={now} />
          ))}
    </div>
  )
}

export function RunsPage() {
  const { svc, client } = useApp()
  const [route, navigate] = useRoute()
  const filter = filterFromParams(route.params)
  const limit = LIMITS.includes(Number(route.params.limit)) ? Number(route.params.limit) : 100
  const grouped = route.params.group !== 'off'
  const deep = route.params.in === '1' && filter.text.trim().length > 0
  // What the filter box shows: the typed text until the address catches up.
  const [draft, setDraft] = useState<{ base: string; text: string } | null>(null)
  const text = draft && draft.base === filter.text ? draft.text : filter.text
  const typing = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [selected, setSelected] = useState<string[]>([])
  const [downloading, setDownloading] = useState(false)
  const [downloadError, setDownloadError] = useState<string | null>(null)

  const setParams = (patch: Record<string, string | undefined>, replace = true) => {
    const params: Record<string, string> = { ...route.params }
    for (const [k, v] of Object.entries(patch)) {
      if (v === undefined || v === '') delete params[k]
      else params[k] = v
    }
    navigate({ ...route, params }, { replace })
  }
  const setFilter = (patch: Partial<RunFilter>) => {
    const next = { ...filter, ...patch }
    const { q, type, status, tasks, reads } = filterToParams(next)
    setParams({ q, type, status, tasks, reads })
  }

  // Typing reaches the address bar after a pause; the timer reads the
  // address as it is then, not as it was when the key was pressed.
  const onType = (value: string) => {
    setDraft({ base: filter.text, text: value })
    clearTimeout(typing.current)
    typing.current = setTimeout(() => {
      const current = parseHash(window.location.hash)
      const params: Record<string, string> = { ...current.params }
      if (value) params.q = value
      else delete params.q
      navigate({ ...current, params }, { replace: true })
    }, 250)
  }

  const listKey = deep ? null : `list:${limit}:${filter.contentType}:${filter.status}:${filter.reads}`
  const list = useAsync(listKey, () =>
    client.list({
      limit,
      content_type: filter.contentType || undefined,
      status: filter.status === 'all' ? undefined : filter.status,
      exclude_light: hidesReads(filter) || undefined,
    }),
  )
  const searchKey = deep ? `search:${filter.text}:${filter.contentType}:${filter.reads}` : null
  const found = useAsync(searchKey, () =>
    client.search(filter.text.trim(), {
      limit: 100,
      content_type: filter.contentType || undefined,
      exclude_light: hidesReads(filter) || undefined,
    }),
  )

  const active = deep ? found : list
  const rows: (IndexRow | SearchResult)[] = deep ? (found.data?.results ?? []) : (list.data?.traces ?? [])
  // In search mode the server already matched the text.
  const shownFilter: RunFilter = deep ? { ...filter, text: '' } : filter

  const toggle = (id: string) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s.slice(-1), id]))

  async function download() {
    setDownloading(true)
    setDownloadError(null)
    try {
      saveBlob(await client.download(), `${svc.id}-traces.zip`)
    } catch (err) {
      setDownloadError(errorText(err))
    } finally {
      setDownloading(false)
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>{svc.title}</h1>
          <p className="muted">
            {list.data
              ? `${plural(list.data.count, 'saved run')} · capture ${list.data.capture_level}${list.data.enabled ? '' : ' · tracing is off'}`
              : 'Every saved run, newest first'}
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          {selected.length === 2 ? (
            <a className="btn btn-primary" href={traceHref(svc.id, selected[0], { compare: selected[1] })}>
              Compare 2 runs
            </a>
          ) : (
            <span className="faint" style={{ alignSelf: 'center', fontSize: 12.5 }}>
              Tick two runs to compare
            </span>
          )}
          <button type="button" className="btn" onClick={download} disabled={downloading} title="Zip of the newest saved runs">
            <Icon name="download" /> {downloading ? 'Preparing…' : 'Download'}
          </button>
        </div>
      </div>

      <div className="filters" role="search">
        <input
          className="input grow"
          type="search"
          placeholder={svc.text.requestPlaceholder}
          aria-label="Filter runs"
          value={text}
          onChange={(e) => onType(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && text.trim()) setParams({ q: text, in: '1' }, false)
          }}
        />
        <button
          type="button"
          className="btn"
          disabled={!text.trim()}
          title={svc.text.searchTitle}
          aria-pressed={deep}
          onClick={() => setParams(deep ? { in: undefined } : { q: text, in: '1' }, false)}
        >
          {deep ? 'Back to list' : 'Search inside runs'}
        </button>
        <select
          className="select"
          aria-label="Content type"
          value={filter.contentType}
          onChange={(e) => setFilter({ contentType: e.target.value })}
        >
          <option value="">All types</option>
          {svc.contentTypes.map((c) => (
            <option key={c.id} value={c.id}>
              {c.label}
            </option>
          ))}
        </select>
        <div className="segmented" role="group" aria-label="Status">
          {(['all', 'ok', 'error'] as const).map((s) => (
            <button key={s} type="button" aria-pressed={filter.status === s} onClick={() => setFilter({ status: s })}>
              {s === 'all' ? 'All' : s === 'ok' ? 'OK' : 'Failed'}
            </button>
          ))}
        </div>
        <label className="check">
          <input type="checkbox" checked={grouped} onChange={(e) => setParams({ group: e.target.checked ? undefined : 'off' })} />
          Group chains
        </label>
        <label className="check">
          <input type="checkbox" checked={filter.hideTasks} onChange={(e) => setFilter({ hideTasks: e.target.checked })} />
          Hide task runs
        </label>
        <label className="check" title="Page loads that only read data, such as the notification bell">
          <input type="checkbox" checked={filter.reads} onChange={(e) => setFilter({ reads: e.target.checked })} />
          Show quick reads
        </label>
        {!deep ? (
          <select
            className="select"
            aria-label="How many runs"
            value={limit}
            onChange={(e) => setParams({ limit: e.target.value })}
          >
            {LIMITS.map((n) => (
              <option key={n} value={n}>
                Newest {n}
              </option>
            ))}
          </select>
        ) : null}
        <button type="button" className="btn btn-ghost" onClick={active.reload} aria-label="Refresh">
          {active.loading ? <Spinner /> : <Icon name="refresh" />}
        </button>
      </div>

      {downloadError ? <Notice tone="error" title="Download failed">{downloadError}</Notice> : null}
      {active.error ? <ErrorNotice error={active.error} onRetry={active.reload} /> : null}
      {deep && found.data ? (
        <p className="muted" style={{ marginTop: -4 }}>
          {plural(found.data.count, 'run')} mention “{found.data.query}” · searched the newest {formatInt(found.data.scanned_runs)}
          {found.data.truncated ? ' (older runs not searched)' : ''}
        </p>
      ) : null}

      <div className={active.loading && rows.length ? 'loading' : undefined}>
        <RunsList
          svc={svc}
          rows={rows}
          grouped={grouped}
          filter={shownFilter}
          selected={selected}
          onToggle={toggle}
          search={deep ? filter.text : undefined}
          now={active.at}
        />
        {!active.loading && !active.error && !filterRuns(rows, { ...shownFilter, hideTasks: false }, svc).length ? (
          <div className="card">
            <Empty>
              {rows.length || deep || filter.text || filter.contentType || filter.status !== 'all'
                ? 'No runs match these filters.'
                : svc.text.emptyTraces}
            </Empty>
          </div>
        ) : null}
        {active.loading && !rows.length ? (
          <div className="card">
            <Empty>
              <Spinner /> Loading runs…
            </Empty>
          </div>
        ) : null}
      </div>
    </>
  )
}
