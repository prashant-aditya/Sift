import { NextResponse } from "next/server";
import { safeRedirect } from "@/lib/safe-redirect";
import { AUTH_NEXT_COOKIE } from "@/lib/social-auth";
import { createServerSupabaseClient } from "@/lib/supabase";
import { cookies } from "next/headers";

export async function GET(request: Request) {
  const { searchParams, origin } = new URL(request.url);
  const code = searchParams.get("code");
  const cookieStore = await cookies();
  const next = safeRedirect(searchParams.get("next") ?? cookieStore.get(AUTH_NEXT_COOKIE)?.value);
  cookieStore.delete({ name: AUTH_NEXT_COOKIE, path: "/auth/callback" });

  if (code) {
    const supabase = createServerSupabaseClient(cookieStore);

    if (supabase) {
      const { error } = await supabase.auth.exchangeCodeForSession(code);
      if (!error) {
        return NextResponse.redirect(`${origin}${next}`);
      }
    }
  }

  const retry = new URL("/auth/login?error=auth_callback_failed", origin);
  if (next !== "/") retry.searchParams.set("redirect", next);
  return NextResponse.redirect(retry);
}
