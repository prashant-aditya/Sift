/** Fetch client for one service's viewer routes. */
import type { ServiceConfig } from '../config/services.ts'
import type {
  Bucket,
  CostReport,
  ListResponse,
  MeResponse,
  RateCardResponse,
  SearchResponse,
  Trace,
} from './types.ts'

export const REQUEST_TIMEOUT_MS = 30_000

export type ApiErrorKind = 'unauthorized' | 'forbidden' | 'viewer_off' | 'not_found' | 'network' | 'server'

export class ApiError extends Error {
  readonly status: number
  readonly kind: ApiErrorKind

  constructor(status: number, kind: ApiErrorKind, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.kind = kind
  }
}

export interface ListQuery {
  limit?: number
  content_type?: string
  parent_task_id?: string
  status?: 'ok' | 'error'
  /** Leave out quick reads (page loads that only read data). */
  exclude_light?: boolean
}

export interface CostQuery {
  from?: string
  to?: string
  content_type?: string
  model?: string
  provider?: string
  bucket?: Bucket
}

type Query = Record<string, string | number | boolean | undefined | null>

export function buildUrl(svc: ServiceConfig, path: string, query: Query = {}): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value))
  }
  const qs = search.toString()
  return `${svc.apiBase}${svc.tracePrefix}${path}${qs ? `?${qs}` : ''}`
}

async function detailOf(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') return body.detail
  } catch {
    // not JSON
  }
  return res.statusText || `HTTP ${res.status}`
}

/** The viewer routes answer 404 for everything while the viewer is off. */
function errorFor(status: number, detail: string, path: string): ApiError {
  if (status === 401) return new ApiError(status, 'unauthorized', detail || 'Sign in again')
  if (status === 403) return new ApiError(status, 'forbidden', detail || 'This account is not a traces viewer')
  if (status === 404 && (path === '' || path === '/me' || detail === 'Not Found'))
    return new ApiError(
      status,
      'viewer_off',
      'The trace viewer is off on this backend. Start it with APP_ENV=development.',
    )
  if (status === 404) return new ApiError(status, 'not_found', detail)
  return new ApiError(status, 'server', detail)
}

export interface Client {
  list(query?: ListQuery): Promise<ListResponse>
  search(q: string, query?: { limit?: number; content_type?: string; max_runs?: number; exclude_light?: boolean }): Promise<SearchResponse>
  trace(traceId: string): Promise<Trace>
  costs(query?: CostQuery): Promise<CostReport>
  rateCard(query?: { from?: string; to?: string }): Promise<RateCardResponse>
  me(): Promise<MeResponse>
  download(traceId?: string): Promise<Blob>
}

export function createClient(
  svc: ServiceConfig,
  getToken: () => string | null,
  fetchImpl: typeof fetch = (...args) => fetch(...args),
): Client {
  async function request(path: string, query: Query = {}): Promise<Response> {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS)
    const headers: Record<string, string> = { Accept: 'application/json' }
    const token = getToken()
    if (token) headers.Authorization = `Bearer ${token}`
    let res: Response
    try {
      res = await fetchImpl(buildUrl(svc, path, query), { headers, signal: controller.signal })
    } catch (err) {
      const aborted = err instanceof DOMException && err.name === 'AbortError'
      throw new ApiError(
        0,
        'network',
        aborted
          ? `${svc.label} did not answer within ${REQUEST_TIMEOUT_MS / 1000} s`
          : `Cannot reach ${svc.label} (${svc.apiBase}). Is the backend running?`,
      )
    } finally {
      clearTimeout(timer)
    }
    if (!res.ok) {
      // The dev proxy answers 502/504 when the upstream is down.
      if (res.status === 502 || res.status === 503 || res.status === 504) {
        throw new ApiError(res.status, 'network', `Cannot reach ${svc.label}: the proxy answered ${res.status}`)
      }
      throw errorFor(res.status, await detailOf(res), path)
    }
    return res
  }

  async function getJson<T>(path: string, query?: Query): Promise<T> {
    const res = await request(path, query)
    return (await res.json()) as T
  }

  return {
    list: (query = {}) => getJson<ListResponse>('', { ...query }),
    search: (q, query = {}) => getJson<SearchResponse>('/search', { q, ...query }),
    trace: (traceId) => getJson<Trace>(`/${encodeURIComponent(traceId)}`),
    costs: (query = {}) => getJson<CostReport>('/costs', { ...query }),
    rateCard: (query = {}) => getJson<RateCardResponse>('/rate-card', { ...query }),
    me: () => getJson<MeResponse>('/me'),
    download: async (traceId) => {
      const res = await request('/download', traceId ? { trace_id: traceId } : {})
      return res.blob()
    },
  }
}

/** Runs `fn` over `items` with at most `limit` in flight; keeps input order. */
export async function mapLimit<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<PromiseSettledResult<R>[]> {
  const out: PromiseSettledResult<R>[] = Array.from({ length: items.length })
  let next = 0
  async function worker() {
    while (next < items.length) {
      const index = next++
      try {
        out[index] = { status: 'fulfilled', value: await fn(items[index]) }
      } catch (reason) {
        out[index] = { status: 'rejected', reason }
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker))
  return out
}

export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
