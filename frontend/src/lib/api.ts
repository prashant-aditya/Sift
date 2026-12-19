import { createClient } from "@/lib/supabase";

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    public body: unknown,
  ) {
    super(`API error ${status}`);
    this.name = "ApiError";
  }
}

/**
 * Bearer header for the signed-in Supabase user, or `{}` when anonymous.
 *
 * Reads the session through the Supabase client rather than parsing the
 * `sb-*-auth-token` cookie directly: `@supabase/ssr` base64-encodes and
 * chunks that cookie, and `getSession()` also refreshes an expired token.
 */
export async function getAuthHeaders(): Promise<Record<string, string>> {
  if (typeof window === "undefined") return {};
  const supabase = createClient();
  if (!supabase) return {};
  try {
    const { data } = await supabase.auth.getSession();
    const token = data.session?.access_token;
    return token ? { Authorization: `Bearer ${token}` } : {};
  } catch {
    return {};
  }
}

export async function apiFetch<T>(
  path: string,
  options?: RequestInit,
): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(await getAuthHeaders()),
      ...options?.headers,
    },
  });

  if (!res.ok) {
    const body = await res.json().catch(() => ({ message: res.statusText }));
    throw new ApiError(res.status, body);
  }

  // DELETE endpoints reply 204 with an empty body.
  if (res.status === 204) return undefined as T;

  return res.json() as Promise<T>;
}

export async function apiFetchBlob(
  path: string,
  options?: RequestInit,
): Promise<Blob> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      ...(await getAuthHeaders()),
      ...options?.headers,
    },
  });

  if (!res.ok) {
    const body = await res.json().catch(() => ({ message: res.statusText }));
    throw new ApiError(res.status, body);
  }

  return res.blob();
}

/**
 * A short, user-facing description of a failed API call, for toasts.
 * Prefers the server's `detail` message; falls back to the HTTP status.
 */
export function apiErrorMessage(error: unknown, fallback = "Something went wrong."): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Sign in to do that.";
    if (error.status === 403) return "You don't have access to this.";
    if (error.status === 404) return "Not found. It may have been deleted.";
    const detail = (error.body as { detail?: unknown } | null)?.detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    return `${fallback} (HTTP ${error.status})`;
  }
  if (error instanceof TypeError) return "Couldn't reach the Sift server.";
  return fallback;
}

export function sseUrl(path: string): string {
  return `${API_BASE}${path}`;
}
