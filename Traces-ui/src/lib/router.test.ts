import { describe, expect, it } from 'vitest'
import { formatHash, isTraceId, parseHash, traceHref } from './router.ts'

describe('router', () => {
  it('parses the three pages', () => {
    expect(parseHash('')).toEqual({ service: 'sift', page: 'traces', params: {} })
    expect(parseHash('#/sift/price?bucket=hour')).toEqual({ service: 'sift', page: 'price', params: { bucket: 'hour' } })
    const id = 'DB973FB72B5948F4ABB46FE02415CC51'
    expect(parseHash(`#/sift/traces/${id}?span=abc&compare=1234`)).toEqual({
      service: 'sift',
      page: 'trace',
      traceId: id.toLowerCase(),
      params: { span: 'abc', compare: '1234' },
    })
  })

  it('falls back to the list for unknown services and bad ids', () => {
    expect(parseHash('#/nope/traces').service).toBe('sift')
    expect(parseHash('#/sift/traces/../../etc').page).toBe('traces')
    expect(isTraceId('xyz')).toBe(false)
    expect(isTraceId('abcd')).toBe(true)
  })

  it('round-trips and drops empty params', () => {
    const href = traceHref('sift', 'abcd1234', { span: 's1', compare: '' })
    expect(href).toBe('#/sift/traces/abcd1234?span=s1')
    expect(formatHash(parseHash(href))).toBe(href)
    expect(formatHash({ service: 'sift', page: 'traces', params: { q: 'a b' } })).toBe('#/sift/traces?q=a+b')
  })
})
