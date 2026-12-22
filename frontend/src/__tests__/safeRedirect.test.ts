import { describe, expect, it } from "vitest";
import { safeRedirect } from "@/lib/safe-redirect";

describe("safeRedirect", () => {
  it.each(["/", "/dashboard", "/sessions/abc?share=t#turn-1", "/?q=a%20b"])("keeps %s", (path) => {
    expect(safeRedirect(path)).toBe(path);
  });

  it.each([
    null,
    "",
    "dashboard",
    "@evil.com",
    ".evil.com",
    "https://evil.com",
    "//evil.com",
    "/\\evil.com",
    "/\t/evil.com",
    "/.//evil.com",
    "javascript:alert(1)",
  ])("sends %j to the home page", (target) => {
    expect(safeRedirect(target)).toBe("/");
  });
});
