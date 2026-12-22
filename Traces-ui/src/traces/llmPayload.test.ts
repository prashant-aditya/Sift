import { describe, expect, it } from 'vitest'
import { llmSpan, span } from '../test/builders.ts'
import { cutChars, cutCharsDeep, isLlmCall, llmCallView, originalLength, toMessages } from './llmPayload.ts'

describe('truncation marker', () => {
  it('reads the exact backend marker', () => {
    expect(cutChars('abc…[truncated 1234 chars]')).toBe(1234)
    expect(cutChars('whole text')).toBe(0)
    expect(cutChars(null)).toBe(0)
  })

  it('adds every marker in nested values', () => {
    expect(cutCharsDeep({ a: 'x…[truncated 5 chars]', b: ['y…[truncated 7 chars]', 3] })).toBe(12)
  })

  it('computes the real length: captured − marker + N', () => {
    const text = `${'a'.repeat(10)}…[truncated 90 chars]`
    expect(originalLength(text)).toBe(100)
  })

  it('ignores look-alike text', () => {
    expect(cutChars('[truncated 5 chars]')).toBe(0)
  })
})

describe('messages', () => {
  it('keeps role and content and stringifies parts', () => {
    const msgs = toMessages([
      { role: 'user', content: 'hi' },
      { role: 'model', parts: [{ text: 'a' }] },
      '…[3 more of 53]',
    ])
    expect(msgs[0]).toMatchObject({ role: 'user', content: 'hi', cut: 0, chars: 2 })
    expect(msgs[1].role).toBe('model')
    expect(msgs[1].content).toContain('"text": "a"')
    expect(msgs[2].role).toBe('note')
  })

  it('returns nothing for a non-list', () => {
    expect(toMessages(undefined)).toEqual([])
  })
})

describe('llmCallView', () => {
  it('is null for other spans', () => {
    expect(isLlmCall(span('synthesize'))).toBe(false)
    expect(llmCallView(span('synthesize'))).toBeNull()
  })

  it('reads attributes, settings and the answer', () => {
    const view = llmCallView(llmSpan({ cost: 0.002, input: 900, output: 40, answer: 'Python is a language [1].' }))!
    expect(view.provider).toBe('google')
    expect(view.cost).toBe(0.002)
    expect(view.priced).toBe(true)
    expect(view.inputTokens).toBe(900)
    expect(view.totalTokens).toBe(940)
    expect(view.settings).toEqual({ temperature: 0.3 })
    expect(view.messages).toHaveLength(2)
    expect(view.answer).toBe('Python is a language [1].')
    expect(view.failed).toBe(false)
  })

  it('takes the last good attempt as the answer and flags failed ones', () => {
    const view = llmCallView(
      llmSpan({
        attempts: [
          { attempt: 1, source: 'sdk', api_error: 'RateLimitError: slow down', duration_ms: 10 },
          { attempt: 2, source: 'sdk', raw_output: 'second', usage_unknown: true },
        ],
      }),
    )!
    expect(view.attempts[0].failed).toBe(true)
    expect(view.attempts[1].usageUnknown).toBe(true)
    expect(view.answer).toBe('second')
    expect(view.attemptCount).toBe(2)
  })

  it('counts cut chars across prompt and output', () => {
    const s = llmSpan({ prompt: 'q…[truncated 100 chars]', answer: 'a…[truncated 20 chars]' })
    expect(llmCallView(s)!.cut).toBe(120)
  })

  it('reads priced=false as unpriced', () => {
    expect(llmCallView(llmSpan({ priced: false }))!.priced).toBe(false)
  })
})
