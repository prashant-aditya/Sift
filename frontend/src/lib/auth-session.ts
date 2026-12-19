import type { Session } from "@supabase/supabase-js";
import { createClient } from "@/lib/supabase";

/**
 * One shared copy of the Supabase session for the whole page.
 *
 * Every `supabase.auth.getSession()` / `getUser()` call takes a browser lock.
 * A page load makes many API calls and mounts several `useAuth()` users at
 * once; when they all asked Supabase directly, a slow one held the lock past
 * 5 s and Supabase stole it ("Lock ... was released because another request
 * stole it"), aborting the rest. Here Supabase is asked at most once at a
 * time, and every later read comes from memory, kept fresh by
 * `onAuthStateChange` (sign-in, sign-out and token refresh).
 */

type Listener = (session: Session | null) => void;

/** Refresh through Supabase when the cached token has under this long left. */
const EXPIRY_MARGIN_SECONDS = 30;

let current: Session | null = null;
let loaded = false;
let loading: Promise<Session | null> | null = null;
let subscribed = false;
const listeners = new Set<Listener>();

function nearlyExpired(session: Session | null): boolean {
  if (!session?.expires_at) return false;
  return session.expires_at - Date.now() / 1000 < EXPIRY_MARGIN_SECONDS;
}

function setSession(session: Session | null): void {
  current = session;
  loaded = true;
  listeners.forEach((listener) => listener(session));
}

/** Starts the single auth-state subscription (browser only). */
function ensureSubscribed(): void {
  if (subscribed || typeof window === "undefined") return;
  const supabase = createClient();
  if (!supabase) return;
  subscribed = true;
  // Keep this callback synchronous: calling Supabase from inside it can deadlock.
  supabase.auth.onAuthStateChange((_event, session) => setSession(session));
}

/** The signed-in session, or null. Safe to call from many places at once. */
export function getCurrentSession(): Promise<Session | null> {
  if (typeof window === "undefined") return Promise.resolve(null);
  const supabase = createClient();
  if (!supabase) return Promise.resolve(null);

  ensureSubscribed();
  if (loaded && !nearlyExpired(current)) return Promise.resolve(current);

  if (!loading) {
    loading = supabase.auth
      .getSession()
      .then(({ data }) => {
        setSession(data.session);
        return data.session;
      })
      .catch(() => null)
      .finally(() => {
        loading = null;
      });
  }
  return loading;
}

/** Calls `listener` whenever the session changes; returns an unsubscribe. */
export function subscribeToSession(listener: Listener): () => void {
  ensureSubscribed();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Test helper: forget everything. */
export function resetAuthSession(): void {
  current = null;
  loaded = false;
  loading = null;
  subscribed = false;
  listeners.clear();
}
