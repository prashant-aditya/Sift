import { safeRedirect } from "@/lib/safe-redirect";
import { AUTH_NEXT_COOKIE } from "@/lib/social-auth";
import { createServerSupabaseClient } from "@/lib/supabase";
import { cookies } from "next/headers";

/**
 * A redirect by path alone. Behind Docker or a proxy, request.url holds the server's
 * own address, not the one the visitor typed.
 */
function redirectTo(path: string): Response {
  return new Response(null, { status: 307, headers: { Location: path } });
}

export async function GET(request: Request) {
  const { searchParams } = new URL(request.url);
  const code = searchParams.get("code");
  const cookieStore = await cookies();
  const next = safeRedirect(searchParams.get("next") ?? cookieStore.get(AUTH_NEXT_COOKIE)?.value);
  cookieStore.delete({ name: AUTH_NEXT_COOKIE, path: "/auth/callback" });

  if (code) {
    const supabase = createServerSupabaseClient(cookieStore);

    if (supabase) {
      const { error } = await supabase.auth.exchangeCodeForSession(code);
      if (!error) {
        return redirectTo(next);
      }
    }
  }

  const query = new URLSearchParams({ error: "auth_callback_failed" });
  if (next !== "/") query.set("redirect", next);
  return redirectTo(`/auth/login?${query}`);
}
