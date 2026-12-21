import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Suggestion } from "@/types/suggestion";

const api = vi.hoisted(() => ({
  fetchSuggestions: vi.fn(),
  refreshSuggestions: vi.fn(),
  dismissSuggestion: vi.fn(),
}));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));

vi.mock("@/lib/suggestions", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/suggestions")>()),
  ...api,
}));
vi.mock("sonner", () => ({ toast }));

import { SuggestionCards } from "@/components/dashboard/SuggestionCards";
import { MOCK_SUGGESTIONS } from "@/lib/suggestions";

const [stale, compare, gap, trending] = MOCK_SUGGESTIONS as Suggestion[];

beforeEach(() => {
  api.fetchSuggestions.mockResolvedValue([stale, compare, gap, trending]);
  api.dismissSuggestion.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.clearAllMocks();
});

describe("SuggestionCards", () => {
  it("shows each suggestion with its kind, reasoning, question and actions", async () => {
    render(<SuggestionCards />);
    const list = await screen.findByRole("list");
    const cards = within(list).getAllByRole("listitem");
    expect(cards).toHaveLength(4);

    const first = within(list).getByRole("listitem", { name: "Catch up on kubernetes" });
    expect(within(first).getByText("Needs an update")).toBeInTheDocument();
    expect(within(first).getByText(stale.reasoning)).toBeInTheDocument();
    expect(within(first).getByText(stale.suggested_query)).toBeInTheDocument();
    const research = within(first).getByRole("link", { name: /research now/i });
    const href = new URL(research.getAttribute("href") ?? "", "http://x");
    expect(href.searchParams.get("suggestion")).toBe(stale.id);
    expect(href.searchParams.get("q")).toBe(stale.suggested_query);

    expect(
      cards.map((c) => c.getAttribute("data-suggestion-type")),
    ).toEqual(["stale_knowledge", "incomplete_comparison", "knowledge_gap", "trending"]);

    const news = within(list).getByRole("listitem", { name: "In the news: rust" });
    expect(within(news).getByRole("link", { name: /read the story/i })).toHaveAttribute(
      "target",
      "_blank",
    );
    expect(within(first).queryByRole("link", { name: /read the story/i })).toBeNull();
  });

  it("dismisses a card, and puts it back if that fails", async () => {
    const user = userEvent.setup();
    render(<SuggestionCards />);
    await screen.findByRole("list");

    await user.click(screen.getByRole("button", { name: "Dismiss: Explore vector clocks" }));
    expect(api.dismissSuggestion).toHaveBeenCalledWith(gap.id);
    expect(screen.queryByRole("listitem", { name: "Explore vector clocks" })).toBeNull();

    api.dismissSuggestion.mockRejectedValueOnce(new Error("offline"));
    await user.click(screen.getByRole("button", { name: "Dismiss: Compare kafka and rabbitmq" }));
    await waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(
      screen.getAllByRole("listitem").map((c) => c.getAttribute("data-suggestion-type")),
    ).toEqual(["stale_knowledge", "incomplete_comparison", "trending"]);
  });

  it("checks for new suggestions on request", async () => {
    const user = userEvent.setup();
    api.fetchSuggestions.mockResolvedValue([]);
    api.refreshSuggestions.mockResolvedValue([gap]);
    render(<SuggestionCards />);

    expect(await screen.findByText("No suggestions right now")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /check now/i }));
    expect(
      await screen.findByRole("listitem", { name: "Explore vector clocks" }),
    ).toBeInTheDocument();
    expect(toast.success).toHaveBeenCalledWith("Suggestions updated");
  });

  it("offers a retry when loading fails", async () => {
    const user = userEvent.setup();
    api.fetchSuggestions.mockRejectedValueOnce(new Error("down"));
    render(<SuggestionCards />);
    expect(await screen.findByText("Couldn't load suggestions")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findAllByRole("listitem")).toHaveLength(4);
  });
});
