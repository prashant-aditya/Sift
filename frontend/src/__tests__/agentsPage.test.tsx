import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import AgentsPage from "@/app/agents/page";
import { AppRail } from "@/components/layout/AppRail";
import { ResearchComposer } from "@/components/research/ResearchComposer";
import { parseDepth, saveResearchDefaults } from "@/lib/preferences";

const path = vi.hoisted(() => ({ current: "/agents" }));
vi.mock("next/navigation", () => ({
  usePathname: () => path.current,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => window.localStorage.clear());

const working = () =>
  within(screen.getByRole("list", { name: "Agents" }))
    .getAllByRole("listitem")
    .filter((li) => li.dataset.works === "true")
    .map((li) => within(li).getByRole("heading").textContent);

describe("AI Agents in the rail", () => {
  it("is a working link to its page, with no Soon badge", () => {
    render(<AppRail sessions={[]} isLoading={false} onArchive={vi.fn()} />);
    const link = screen.getByRole("link", { name: "AI Agents" });
    expect(link).toHaveAttribute("href", "/agents");
    expect(link).toHaveAttribute("aria-current", "page");
    expect(screen.queryByText("Soon")).not.toBeInTheDocument();
  });
});

describe("AgentsPage", () => {
  it("starts Deep research on the home page", () => {
    render(<AgentsPage />);
    expect(screen.getByRole("link", { name: "Start Deep research" })).toHaveAttribute("href", "/?depth=deep");
  });

  it("shows which agents work on each kind of question", () => {
    render(<AgentsPage />);
    expect(working()).toEqual(["Coordinator", "Academic", "Practitioner", "Fact-checker"]);

    fireEvent.click(screen.getByRole("radio", { name: "Theory" }));
    expect(working()).toEqual(["Coordinator", "Academic"]);

    fireEvent.click(screen.getByRole("radio", { name: "How-to" }));
    expect(working()).toEqual(["Coordinator", "Practitioner"]);

    fireEvent.click(screen.getByRole("radio", { name: "Focused" }));
    expect(working()).toEqual(["Coordinator"]);
    expect(screen.getByRole("status")).toHaveTextContent("Coordinator works on a question like");

    const url = new URL(
      screen.getByRole("link", { name: "Try this question" }).getAttribute("href")!,
      "http://localhost",
    );
    expect(url.pathname).toBe("/");
    expect(url.searchParams.get("depth")).toBe("deep");
    expect(url.searchParams.get("q")).toBe("What is a Bloom filter?");
  });

  it("remembers the reasoning switch", () => {
    render(<AgentsPage />);
    const toggle = screen.getByRole("switch", { name: "Show agent reasoning" });
    expect(toggle).toHaveAttribute("aria-checked", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "true");
    expect(window.localStorage.getItem("sift:show-agent-reasoning")).toBe("1");
  });
});

describe("a depth asked for by a link", () => {
  const checked = () => screen.getByRole("radio", { checked: true });

  it("wins over the saved default, until the person picks one", () => {
    saveResearchDefaults({ depth: "quick", deselected: [] });
    const { rerender } = render(<ResearchComposer isStreaming={false} onSubmit={vi.fn()} />);
    expect(checked()).toHaveTextContent("Quick");

    rerender(<ResearchComposer isStreaming={false} onSubmit={vi.fn()} linkedDepth="deep" />);
    expect(checked()).toHaveTextContent("Deep");

    fireEvent.click(screen.getByRole("radio", { name: "Standard" }));
    expect(checked()).toHaveTextContent("Standard");
  });

  it("ignores depths that don't exist", () => {
    expect(parseDepth("deep")).toBe("deep");
    expect(parseDepth("huge")).toBeUndefined();
    expect(parseDepth(null)).toBeUndefined();
  });
});
