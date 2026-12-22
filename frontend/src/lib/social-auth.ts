export type SocialProvider = "google" | "github";

export const SOCIAL_PROVIDER_NAMES: Record<SocialProvider, string> = {
  google: "Google",
  github: "GitHub",
};

/**
 * Where to go after signing in with Google or GitHub. It travels in a cookie, not
 * in the callback address, so the address stays exactly `/auth/callback`: Supabase
 * compares it with its allow list and sends anything else to the site's home page.
 */
export const AUTH_NEXT_COOKIE = "sift-auth-next";

export function rememberAuthNext(path: string): void {
  const secure = window.location.protocol === "https:" ? "; secure" : "";
  const maxAge = path === "/" ? 0 : 600;
  document.cookie = `${AUTH_NEXT_COOKIE}=${encodeURIComponent(path)}; path=/auth/callback; max-age=${maxAge}; samesite=lax${secure}`;
}
