/**
 * Hash routes:
 *   #/<service>/traces[?q=&type=&status=&tasks=]
 *   #/<service>/traces/<trace_id>[?span=<span_id>&compare=<other_id>&tab=]
 *   #/<service>/price[?from=&to=&type=&model=&provider=&bucket=]
 */
import { DEFAULT_SERVICE, isServiceId, type ServiceId } from '../config/services.ts'

export type Page = 'traces' | 'trace' | 'price'

export interface Route {
  service: ServiceId
  page: Page
  traceId?: string
  params: Record<string, string>
}

const TRACE_ID_RE = /^[0-9a-fA-F]{4,32}$/

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#/, '')
  const [path, query = ''] = raw.split('?', 2)
  const parts = path.split('/').filter(Boolean)
  const params: Record<string, string> = {}
  for (const [key, value] of new URLSearchParams(query)) {
    if (value !== '') params[key] = value
  }
  const service = isServiceId(parts[0]) ? parts[0] : DEFAULT_SERVICE
  const section = parts[1]
  if (section === 'price') return { service, page: 'price', params }
  if (section === 'traces' && parts[2] && TRACE_ID_RE.test(parts[2])) {
    return { service, page: 'trace', traceId: parts[2].toLowerCase(), params }
  }
  return { service, page: 'traces', params }
}

export function formatHash(route: Route): string {
  const base =
    route.page === 'price'
      ? `#/${route.service}/price`
      : route.page === 'trace' && route.traceId
        ? `#/${route.service}/traces/${route.traceId}`
        : `#/${route.service}/traces`
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(route.params)) {
    if (value !== undefined && value !== null && value !== '') search.set(key, value)
  }
  const query = search.toString()
  return query ? `${base}?${query}` : base
}

export function traceHref(service: ServiceId, traceId: string, params: Record<string, string> = {}): string {
  return formatHash({ service, page: 'trace', traceId, params })
}

export function isTraceId(value: string): boolean {
  return TRACE_ID_RE.test(value)
}
