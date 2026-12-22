import { describe, expect, it } from 'vitest'
import { SIFT } from '../config/services.ts'
import { ApiError, buildUrl, createClient, mapLimit } from './client.ts'

function fakeFetch(status: number, body: unknown, seen: { url?: string; auth?: string } = {}): typeof fetch {
  return (async (input: RequestInfo | URL, init?: RequestInit) => {
    seen.url = String(input)
    seen.auth = (init?.headers as Record<string, string>)?.Authorization
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  }) as typeof fetch
}

describe('client', () => {
  it('builds viewer URLs through the proxy, skipping empty params', () => {
    expect(buildUrl(SIFT, '', { limit: 50, content_type: undefined, status: '' })).toBe('/svc/sift/api/v1/traces?limit=50')
    expect(buildUrl(SIFT, '/search', { q: 'a b' })).toBe('/svc/sift/api/v1/traces/search?q=a+b')
  })

  it('sends the bearer token', async () => {
    const seen: { url?: string; auth?: string } = {}
    const client = createClient(SIFT, () => 'tok', fakeFetch(200, { email: 'x@y.z', name: null, org_id: null }, seen))
    expect((await client.me()).email).toBe('x@y.z')
    expect(seen.auth).toBe('Bearer tok')
    expect(seen.url).toBe('/svc/sift/api/v1/traces/me')
  })

  it.each([
    [401, { detail: 'Token has expired' }, 'unauthorized'],
    [403, { detail: 'This account is not a traces viewer' }, 'forbidden'],
    [404, { detail: 'Not Found' }, 'viewer_off'],
    [500, { detail: 'boom' }, 'server'],
    [502, {}, 'network'],
  ])('maps HTTP %i to %s', async (status, body, kind) => {
    const client = createClient(SIFT, () => 't', fakeFetch(status, body))
    await expect(client.list()).rejects.toMatchObject({ kind })
  })

  it('tells a missing trace from a viewer that is off', async () => {
    const client = createClient(SIFT, () => 't', fakeFetch(404, { detail: 'Trace not found' }))
    const err = await client.trace('abcd').catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect((err as ApiError).kind).toBe('not_found')
  })

  it('explains an unreachable backend', async () => {
    const failing = (async () => {
      throw new TypeError('fetch failed')
    }) as typeof fetch
    const err = (await createClient(SIFT, () => null, failing).list().catch((e: unknown) => e)) as ApiError
    expect(err.kind).toBe('network')
    expect(err.message).toContain('/svc/sift')
  })

  it('maps with a concurrency limit and keeps order', async () => {
    let running = 0
    let peak = 0
    const results = await mapLimit([1, 2, 3, 4, 5, 6], 2, async (n) => {
      running += 1
      peak = Math.max(peak, running)
      await new Promise((r) => setTimeout(r, 5))
      running -= 1
      if (n === 4) throw new Error('four')
      return n * 10
    })
    expect(peak).toBe(2)
    expect(results.map((r) => (r.status === 'fulfilled' ? r.value : 'x'))).toEqual([10, 20, 30, 'x', 50, 60])
  })
})
