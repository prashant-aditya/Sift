import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { clearSession, loadSession, saveSession, supabasePasswordLogin } from './session.ts'

class MemoryStorage {
  private data = new Map<string, string>()
  getItem(k: string) {
    return this.data.get(k) ?? null
  }
  setItem(k: string, v: string) {
    this.data.set(k, v)
  }
  removeItem(k: string) {
    this.data.delete(k)
  }
}

const project = { url: 'https://proj.supabase.co', anonKey: 'anon' }

describe('session', () => {
  beforeEach(() => {
    ;(globalThis as { sessionStorage?: unknown }).sessionStorage = new MemoryStorage()
  })
  afterEach(() => {
    delete (globalThis as { sessionStorage?: unknown }).sessionStorage
  })

  it('saves, loads and forgets', () => {
    saveSession({ token: 't', via: 'key', email: null, expiresAt: null })
    expect(loadSession()).toEqual({ token: 't', via: 'key', email: null, expiresAt: null })
    clearSession()
    expect(loadSession()).toBeNull()
  })

  it('drops an expired account token', () => {
    saveSession({ token: 't', via: 'supabase', email: 'a@b.c', expiresAt: 1000 })
    expect(loadSession(999)).not.toBeNull()
    expect(loadSession(1000)).toBeNull()
    expect(loadSession(0)).toBeNull()
  })

  it('ignores junk', () => {
    sessionStorage.setItem('traces-ui.session', '{"token": 5}')
    expect(loadSession()).toBeNull()
    sessionStorage.setItem('traces-ui.session', 'not json')
    expect(loadSession()).toBeNull()
  })
})

describe('supabase sign-in', () => {
  it('posts the password grant and keeps the token', async () => {
    let seen: { url: string; init?: RequestInit } | null = null
    const fetchImpl = (async (url: RequestInfo | URL, init?: RequestInit) => {
      seen = { url: String(url), init }
      return new Response(JSON.stringify({ access_token: 'jwt', expires_in: 3600, user: { email: 'me@x.io' } }), { status: 200 })
    }) as typeof fetch
    const login = await supabasePasswordLogin(project, 'me@x.io', 'pw', fetchImpl, 0)
    expect(login).toEqual({ accessToken: 'jwt', email: 'me@x.io', expiresAt: 3_540_000 })
    expect(seen!.url).toBe('https://proj.supabase.co/auth/v1/token?grant_type=password')
    expect((seen!.init!.headers as Record<string, string>).apikey).toBe('anon')
    expect(JSON.parse(String(seen!.init!.body))).toEqual({ email: 'me@x.io', password: 'pw' })
  })

  it('surfaces the Supabase error text', async () => {
    const fetchImpl = (async () =>
      new Response(JSON.stringify({ error: 'invalid_grant', error_description: 'Invalid login credentials' }), { status: 400 })) as typeof fetch
    await expect(supabasePasswordLogin(project, 'a@b.c', 'x', fetchImpl)).rejects.toThrow('Invalid login credentials')
  })
})
