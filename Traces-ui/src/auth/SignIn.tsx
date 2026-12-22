import { useState, type FormEvent } from 'react'
import { ApiError, createClient } from '../api/client.ts'
import type { ServiceConfig } from '../config/services.ts'
import { saveSession, supabasePasswordLogin, type Session } from './session.ts'

type Mode = 'account' | 'key'

/** Turns a failed /me check into a sentence for the sign-in card. */
export function signInError(err: unknown, svc: ServiceConfig): string {
  if (err instanceof ApiError) {
    if (err.kind === 'unauthorized') return `${svc.label} did not accept this login: ${err.message}`
    if (err.kind === 'forbidden')
      return 'Signed in, but this account is not a traces viewer. Add it to TRACE_VIEWER_EMAILS on the backend.'
    return err.message
  }
  return err instanceof Error ? err.message : 'Sign-in failed'
}

export function SignIn({
  svc,
  reason,
  onSignedIn,
}: {
  svc: ServiceConfig
  reason?: string | null
  onSignedIn: (session: Session) => void
}) {
  const [mode, setMode] = useState<Mode>(svc.supabase ? 'account' : 'key')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [key, setKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function check(session: Session) {
    // The token is only kept once the backend has accepted it.
    const me = await createClient(svc, () => session.token).me()
    const accepted: Session = { ...session, email: me.email ?? session.email }
    saveSession(accepted)
    onSignedIn(accepted)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (mode === 'account' && svc.supabase) {
        const login = await supabasePasswordLogin(svc.supabase, email.trim(), password)
        await check({ token: login.accessToken, via: 'supabase', email: login.email, expiresAt: login.expiresAt })
      } else {
        await check({ token: key.trim(), via: 'key', email: null, expiresAt: null })
      }
    } catch (err) {
      setError(signInError(err, svc))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="signin">
      <div className="card signin-card">
        <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true" width="32" height="32">
          <rect width="32" height="32" rx="7" fill="var(--text)" />
          <rect x="6" y="8" width="14" height="3" rx="1.5" fill="var(--surface)" />
          <rect x="10" y="14.5" width="16" height="3" rx="1.5" fill="var(--series-1)" />
          <rect x="13" y="21" width="9" height="3" rx="1.5" fill="var(--surface)" />
        </svg>
        <h1>Sign in to Traces</h1>
        <p className="muted" style={{ margin: 0 }}>
          Every LLM call {svc.label} makes: prompts, answers, tokens and cost.
        </p>

        {svc.supabase ? (
          <div className="segmented" role="group" aria-label="Sign-in method" style={{ marginTop: 18 }}>
            <button type="button" aria-pressed={mode === 'account'} onClick={() => setMode('account')}>
              {svc.label} account
            </button>
            <button type="button" aria-pressed={mode === 'key'} onClick={() => setMode('key')}>
              Viewer key
            </button>
          </div>
        ) : null}

        {reason ? (
          <p className="form-error" role="alert" style={{ marginBottom: 0 }}>
            {reason}
          </p>
        ) : null}

        <form onSubmit={submit}>
          {mode === 'account' && svc.supabase ? (
            <>
              <div className="field">
                <label htmlFor="email">Email</label>
                <input
                  id="email"
                  className="input"
                  type="email"
                  autoComplete="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="password">Password</label>
                <input
                  id="password"
                  className="input"
                  type="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
            </>
          ) : (
            <div className="field">
              <label htmlFor="key">Viewer key</label>
              <input
                id="key"
                className="input mono"
                type="password"
                autoComplete="off"
                required
                value={key}
                onChange={(e) => setKey(e.target.value)}
              />
              <span className="faint" style={{ fontSize: 12.5 }}>
                TRACE_VIEWER_KEY from the backend's .env
              </span>
            </div>
          )}
          {error ? (
            <div className="form-error" role="alert">
              {error}
            </div>
          ) : null}
          <button className="btn btn-primary" type="submit" disabled={busy} style={{ height: 36, justifyContent: 'center' }}>
            {busy ? 'Checking…' : 'Sign in'}
          </button>
        </form>
        <p className="faint" style={{ fontSize: 12.5, margin: '14px 0 0' }}>
          Kept in this tab only. Signing out forgets it.
        </p>
      </div>
    </div>
  )
}
