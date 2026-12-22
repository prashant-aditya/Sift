/**
 * Where to send someone after sign-in. The value comes from the address bar, so
 * only a path on this site is allowed: "@evil.com", "//evil.com", "/\evil.com"
 * and full addresses all fall back to the home page.
 */
export function safeRedirect(target: string | null | undefined, fallback = "/"): string {
  if (!target || !target.startsWith("/")) return fallback;
  const base = "http://sift.invalid";
  try {
    const url = new URL(target, base);
    if (url.origin !== base) return fallback;
    const path = `${url.pathname}${url.search}${url.hash}`;
    // "/.//evil.com" tidies up into "//evil.com".
    return path.startsWith("//") ? fallback : path;
  } catch {
    return fallback;
  }
}
