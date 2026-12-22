/**
 * Day 28: the session sidebar with a very long history. The roadmap suggests
 * virtualizing past 100 sessions. Measured with 1,000: rendering every row
 * made filtering take 1.7 s (jsdom), so the sidebar shows the newest 100
 * matches and "Show more" adds the next 100 (results in docs/performance.md).
 */
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SessionSidebar } from "@/components/layout/SessionSidebar";
import type { Session } from "@/types/session";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

const COUNT = 1000;
const DAY = 86_400_000;

// Newest first: s-0 is the most recent.
const sessions: Session[] = Array.from({ length: COUNT }, (_, i) => {
  const at = new Date(Date.now() - i * (DAY / 4)).toISOString();
  return {
    id: `s-${i}`,
    title: `Research question number ${i} about ${i % 2 ? "databases" : "networking"}`,
    created_at: at,
    updated_at: at,
  };
});

const rows = () => screen.getAllByRole("listitem");

describe("session sidebar with 1,000 sessions", () => {
  it("shows the newest 100, more on request, and filters every session", () => {
    const t0 = performance.now();
    render(
      <SessionSidebar sessions={[...sessions].reverse()} isLoading={false} onArchive={() => {}} />,
    );
    const renderMs = performance.now() - t0;
    expect(rows()).toHaveLength(100);
    expect(screen.getByText("Research question number 0 about networking")).toBeInTheDocument();
    expect(screen.queryByText("Research question number 100 about networking")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Show 100 more (900 not shown)" }));
    expect(rows()).toHaveLength(200);

    // The filter searches all 1,000 and starts again from the newest 100.
    const t1 = performance.now();
    fireEvent.change(screen.getByLabelText("Filter sessions"), { target: { value: "number 999 " } });
    const filterMs = performance.now() - t1;
    expect(rows()).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /more/ })).toBeNull();

    fireEvent.change(screen.getByLabelText("Filter sessions"), { target: { value: "databases" } });
    expect(rows()).toHaveLength(100);
    expect(screen.getByRole("button", { name: "Show 100 more (400 not shown)" })).toBeVisible();

    console.info(
      `sidebar, ${COUNT} sessions: first render ${renderMs.toFixed(0)} ms, filter ${filterMs.toFixed(0)} ms (jsdom)`,
    );
    // Loose ceilings for jsdom (several times slower than a browser).
    expect(renderMs).toBeLessThan(800);
    expect(filterMs).toBeLessThan(400);
  });
});
