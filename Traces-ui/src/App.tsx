import { useCallback, useMemo, useState } from 'react'
import { createClient } from './api/client.ts'
import { AppContext } from './auth/context.ts'
import { clearSession, loadSession, type Session } from './auth/session.ts'
import { SignIn } from './auth/SignIn.tsx'
import { Icon } from './components/ui.tsx'
import { SERVICES, SERVICE_IDS } from './config/services.ts'
import { useRoute, useTheme, type Theme } from './lib/hooks.ts'
import { formatHash } from './lib/router.ts'
import { PricePage } from './price/PricePage.tsx'
import { RunsPage } from './traces/RunsPage.tsx'
import { TracePage } from './traces/TracePage.tsx'

const THEMES: { id: Theme; icon: 'sun' | 'moon' | 'monitor'; label: string }[] = [
  { id: 'light', icon: 'sun', label: 'Light' },
  { id: 'dark', icon: 'moon', label: 'Dark' },
  { id: 'system', icon: 'monitor', label: 'Match system' },
]

export function App() {
  const [route, navigate] = useRoute()
  const [theme, setTheme] = useTheme()
  const [session, setSession] = useState<Session | null>(() => loadSession())
  const [reason, setReason] = useState<string | null>(null)
  const svc = SERVICES[route.service]

  const token = session?.token ?? null
  const client = useMemo(() => createClient(svc, () => token), [svc, token])

  const signOut = useCallback((why: string | null = null) => {
    clearSession()
    setSession(null)
    setReason(why)
  }, [])
  const onUnauthorized = useCallback(
    (message: string) => signOut(`${svc.label} did not accept this login (${message}). Sign in again.`),
    [signOut, svc.label],
  )

  if (!session) {
    return (
      <SignIn
        svc={svc}
        reason={reason}
        onSignedIn={(s) => {
          setReason(null)
          setSession(s)
        }}
      />
    )
  }

  const nextTheme = THEMES[(THEMES.findIndex((t) => t.id === theme) + 1) % THEMES.length]
  const current = THEMES.find((t) => t.id === theme)!

  return (
    <AppContext.Provider value={{ svc, client, session, onUnauthorized }}>
      <div className="app">
        <header className="topbar">
          <a className="brand" href={formatHash({ service: svc.id, page: 'traces', params: {} })}>
            <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden="true">
              <rect width="32" height="32" rx="7" fill="var(--text)" />
              <rect x="6" y="8" width="14" height="3" rx="1.5" fill="var(--surface)" />
              <rect x="10" y="14.5" width="16" height="3" rx="1.5" fill="var(--series-1)" />
              <rect x="13" y="21" width="9" height="3" rx="1.5" fill="var(--surface)" />
            </svg>
            Traces
          </a>
          {SERVICE_IDS.length > 1 ? (
            <select
              className="select"
              aria-label="Service"
              value={svc.id}
              onChange={(e) => navigate({ service: e.target.value as typeof svc.id, page: route.page === 'price' ? 'price' : 'traces', params: {} })}
            >
              {SERVICE_IDS.map((id) => (
                <option key={id} value={id}>
                  {SERVICES[id].label}
                </option>
              ))}
            </select>
          ) : (
            <span className="chip">{svc.label}</span>
          )}
          <nav className="tabs" aria-label="Sections">
            <a
              className="tab"
              href={formatHash({ service: svc.id, page: 'traces', params: {} })}
              aria-current={route.page !== 'price' ? 'page' : undefined}
            >
              Traces
            </a>
            <a className="tab" href={formatHash({ service: svc.id, page: 'price', params: {} })} aria-current={route.page === 'price' ? 'page' : undefined}>
              Price Tracer
            </a>
          </nav>
          <div className="topbar-right">
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setTheme(nextTheme.id)}
              title={`Theme: ${current.label}. Switch to ${nextTheme.label.toLowerCase()}`}
              aria-label={`Theme: ${current.label}`}
            >
              <Icon name={current.icon} />
            </button>
            <span className="muted" style={{ fontSize: 12.5 }} title={session.via === 'key' ? 'Signed in with the viewer key' : 'Signed in with an account'}>
              {session.email ?? 'viewer key'}
            </span>
            <button type="button" className="btn btn-sm" onClick={() => signOut()}>
              Sign out
            </button>
          </div>
        </header>
        <main className="main">
          {route.page === 'price' ? <PricePage /> : route.page === 'trace' ? <TracePage key={route.traceId} /> : <RunsPage />}
        </main>
      </div>
    </AppContext.Provider>
  )
}
