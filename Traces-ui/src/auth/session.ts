/**
 * The sign-in session: a bearer token kept in sessionStorage (this tab only)
 * and sent to every service. Signing out only forgets it.
 */

export interface Session {
  token: string
  via: 'key' | 'supabase'
  email: string | null
  /** Epoch ms; Supabase access tokens expire, viewer keys do not. */
  expiresAt: number | null
}

const KEY = 'traces-ui.session'

function storage(): Storage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage
  } catch {
    return null
  }
}

export function loadSession(now: number = Date.now()): Session | null {
  const raw = storage()?.getItem(KEY)
  if (!raw) return null
  try {
    const value = JSON.parse(raw) as Partial<Session>
    if (typeof value.token !== 'string' || !value.token) return null
    if (value.via !== 'key' && value.via !== 'supabase') return null
    const expiresAt = typeof value.expiresAt === 'number' ? value.expiresAt : null
    if (expiresAt !== null && expiresAt <= now) {
      clearSession()
      return null
    }
    return { token: value.token, via: value.via, email: value.email ?? null, expiresAt }
  } catch {
    return null
  }
}

export function saveSession(session: Session): void {
  storage()?.setItem(KEY, JSON.stringify(session))
}

export function clearSession(): void {
  storage()?.removeItem(KEY)
}

export interface SupabaseLogin {
  accessToken: string
  expiresAt: number
  email: string | null
}

/** Email + password sign-in against Supabase Auth (no SDK needed). */
export async function supabasePasswordLogin(
  project: { url: string; anonKey: string },
  email: string,
  password: string,
  fetchImpl: typeof fetch = (...args) => fetch(...args),
  now: number = Date.now(),
): Promise<SupabaseLogin> {
  let res: Response
  try {
    res = await fetchImpl(`${project.url}/auth/v1/token?grant_type=password`, {
      method: 'POST',
      headers: { apikey: project.anonKey, 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password }),
    })
  } catch {
    throw new Error('Cannot reach Supabase. Check VITE_SUPABASE_URL.')
  }
  let body: Record<string, unknown> = {}
  try {
    body = (await res.json()) as Record<string, unknown>
  } catch {
    // keep empty
  }
  if (!res.ok || typeof body.access_token !== 'string') {
    const message =
      (typeof body.error_description === 'string' && body.error_description) ||
      (typeof body.msg === 'string' && body.msg) ||
      (typeof body.message === 'string' && body.message) ||
      'Email or password is wrong'
    throw new Error(message)
  }
  const expiresIn = typeof body.expires_in === 'number' ? body.expires_in : 3600
  const user = body.user as { email?: unknown } | undefined
  return {
    accessToken: body.access_token,
    // Ask for a new sign-in a minute before the token runs out.
    expiresAt: now + Math.max(60, expiresIn - 60) * 1000,
    email: typeof user?.email === 'string' ? user.email : email,
  }
}
