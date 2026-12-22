import { createBrowserClient } from "@supabase/ssr";
import { createServerClient } from "@supabase/ssr";
import type { SupabaseClient } from "@supabase/supabase-js";
import type { cookies } from "next/headers";
import type { SocialProvider } from "@/lib/social-auth";

const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL ?? "";
const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY ?? "";

export function isSupabaseConfigured(): boolean {
  return supabaseUrl.length > 0 && supabaseAnonKey.length > 0;
}

/**
 * Whether the Supabase project accepts this provider. Without this check, a
 * switched-off provider lands the visitor on Supabase's raw JSON error page.
 * Says yes when the settings can't be read, so a slow answer never blocks sign-in.
 */
export async function isProviderEnabled(provider: SocialProvider): Promise<boolean> {
  try {
    const response = await fetch(`${supabaseUrl.replace(/\/+$/, "")}/auth/v1/settings`, {
      headers: { apikey: supabaseAnonKey },
      signal: AbortSignal.timeout(3000),
    });
    const settings = await response.json();
    return settings?.external?.[provider] !== false;
  } catch {
    return true;
  }
}

let browserClient: SupabaseClient | null = null;

/** The browser client: one instance per page, so there is one auth lock owner. */
export function createClient(): SupabaseClient | null {
  if (!isSupabaseConfigured()) return null;
  if (typeof window === "undefined") {
    return createBrowserClient(supabaseUrl, supabaseAnonKey);
  }
  browserClient ??= createBrowserClient(supabaseUrl, supabaseAnonKey);
  return browserClient;
}

export function createServerSupabaseClient(
  cookieStore: Awaited<ReturnType<typeof cookies>>,
): SupabaseClient | null {
  if (!isSupabaseConfigured()) return null;
  return createServerClient(supabaseUrl, supabaseAnonKey, {
    cookies: {
      getAll() {
        return cookieStore.getAll();
      },
      setAll(cookiesToSet) {
        try {
          cookiesToSet.forEach(({ name, value, options }) =>
            cookieStore.set(name, value, options),
          );
        } catch {
          // setAll can fail in Server Components — safe to ignore
        }
      },
    },
  });
}
