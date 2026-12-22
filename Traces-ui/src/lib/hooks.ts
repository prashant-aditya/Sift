import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { formatHash, parseHash, type Route } from './router.ts'

function subscribeHash(onChange: () => void): () => void {
  window.addEventListener('hashchange', onChange)
  return () => window.removeEventListener('hashchange', onChange)
}

function readHash(): string {
  return window.location.hash
}

export function useRoute(): [Route, (next: Route, opts?: { replace?: boolean }) => void] {
  const hash = useSyncExternalStore(subscribeHash, readHash, () => '')
  const route = parseHash(hash)
  const navigate = useCallback((next: Route, opts: { replace?: boolean } = {}) => {
    const target = formatHash(next)
    if (target === window.location.hash) return
    if (opts.replace) {
      window.history.replaceState(null, '', target)
      window.dispatchEvent(new HashChangeEvent('hashchange'))
    } else {
      window.location.hash = target
    }
  }, [])
  return [route, navigate]
}

export interface AsyncState<T> {
  data: T | null
  error: unknown
  loading: boolean
  /** When the shown data arrived (epoch ms); 0 before the first answer. */
  at: number
  reload: () => void
}

interface Settled<T> {
  request: string | null
  data: T | null
  error: unknown
  at: number
}

/**
 * Loads data for the given key. While a new key loads, the previous data
 * stays (the screen dims instead of flashing empty). Stale answers are
 * dropped. `loading` is derived: the last settled request is not this one.
 */
export function useAsync<T>(key: string | null, load: () => Promise<T>): AsyncState<T> {
  const [settled, setSettled] = useState<Settled<T>>({ request: null, data: null, error: null, at: 0 })
  const [nonce, setNonce] = useState(0)
  const loadRef = useRef(load)
  useEffect(() => {
    loadRef.current = load
  })
  const request = key === null ? null : `${key}#${nonce}`

  useEffect(() => {
    if (request === null) return
    let live = true
    loadRef.current().then(
      (data) => {
        if (live) setSettled({ request, data, error: null, at: Date.now() })
      },
      (error: unknown) => {
        if (live) setSettled((s) => ({ request, data: s.data, error, at: s.at }))
      },
    )
    return () => {
      live = false
    }
  }, [request])

  const reload = useCallback(() => setNonce((n) => n + 1), [])
  return {
    data: key === null ? null : settled.data,
    error: request !== null && settled.request === request ? settled.error : null,
    loading: request !== null && settled.request !== request,
    at: settled.at,
    reload,
  }
}

export type Theme = 'light' | 'dark' | 'system'

const THEME_KEY = 'traces-ui.theme'

export function useTheme(): [Theme, (theme: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      const saved = localStorage.getItem(THEME_KEY)
      return saved === 'light' || saved === 'dark' ? saved : 'system'
    } catch {
      return 'system'
    }
  })
  useEffect(() => {
    const root = document.documentElement
    if (theme === 'system') delete root.dataset.theme
    else root.dataset.theme = theme
    try {
      if (theme === 'system') localStorage.removeItem(THEME_KEY)
      else localStorage.setItem(THEME_KEY, theme)
    } catch {
      // storage off
    }
  }, [theme])
  return [theme, setTheme]
}
