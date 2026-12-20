import { render, renderHook, screen, fireEvent, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch: (...args: unknown[]) => apiFetch(...args),
}));

import {
  sourceDisplayName,
  toSourceConfigs,
  useSources,
  type ApiSource,
} from "@/hooks/useSources";
import { SourceToggle } from "@/components/research/SourceToggle";
import { SearchBar } from "@/components/research/SearchBar";
import { ResearchComposer } from "@/components/research/ResearchComposer";
import { SOURCES } from "@/lib/constants";

const API_SOURCES: ApiSource[] = [
  {
    name: "duckduckgo",
    display_name: "DuckDuckGo Web Search",
    description: "General web search",
    kind: "builtin",
    available: true,
    unavailable_reason: null,
  },
  {
    name: "reddit",
    display_name: "Reddit",
    kind: "builtin",
    available: false,
    unavailable_reason: "needs REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET",
  },
  {
    name: "stackoverflow",
    display_name: "Stack Overflow",
    description: "Programming Q&A",
    kind: "plugin",
    available: true,
    unavailable_reason: null,
  },
];

afterEach(() => {
  apiFetch.mockReset();
  vi.unstubAllEnvs();
});

describe("toSourceConfigs", () => {
  it("keeps known styles and adds availability", () => {
    const [ddg, reddit, so] = toSourceConfigs(API_SOURCES);
    // Known source: client style and short name win.
    expect(ddg.displayName).toBe("DuckDuckGo");
    expect(ddg.color).toBe(SOURCES[0].color);
    expect(ddg.available).toBe(true);
    expect(ddg.description).toBe("General web search");

    expect(reddit.available).toBe(false);
    expect(reddit.unavailableReason).toMatch(/REDDIT_CLIENT_ID/);

    // Plugin: generic style, server's display name.
    expect(so).toMatchObject({
      name: "stackoverflow",
      displayName: "Stack Overflow",
      kind: "plugin",
      available: true,
      unavailableReason: null,
    });
  });

  it("normalises aliases and drops duplicates and blanks", () => {
    const configs = toSourceConfigs([
      { name: "ddg" },
      { name: "duckduckgo" },
      { name: "" },
    ]);
    expect(configs.map((c) => c.name)).toEqual(["duckduckgo"]);
    expect(configs[0].available).toBe(true);
  });
});

describe("useSources", () => {
  it("loads the server list and remembers plugin display names", async () => {
    apiFetch.mockResolvedValue(API_SOURCES);
    const { result } = renderHook(() => useSources());
    expect(result.current.isLoading).toBe(true);

    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/sources");
    expect(result.current.sources.map((s) => s.name)).toEqual([
      "duckduckgo",
      "reddit",
      "stackoverflow",
    ]);
    expect(sourceDisplayName("stackoverflow")).toBe("Stack Overflow");
    expect(sourceDisplayName("wikipedia")).toBe("Wikipedia");
  });

  it("falls back to the built-in list when the request fails", async () => {
    apiFetch.mockRejectedValue(new Error("offline"));
    const { result } = renderHook(() => useSources());
    await waitFor(() => expect(result.current.error).toBe("offline"));
    expect(result.current.sources).toBe(SOURCES);
  });

  it("does not call the API in mock mode", () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");
    const { result } = renderHook(() => useSources());
    expect(apiFetch).not.toHaveBeenCalled();
    expect(result.current.isLoading).toBe(false);
    expect(result.current.sources).toBe(SOURCES);
  });
});

describe("SourceToggle when unavailable", () => {
  const reddit = toSourceConfigs(API_SOURCES)[1];

  it("explains why and ignores clicks and keys", () => {
    const onToggle = vi.fn();
    render(<SourceToggle source={reddit} active onToggle={onToggle} />);

    const chip = screen.getByRole("switch", { name: "Toggle Reddit source" });
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip).toHaveAttribute("aria-checked", "false");
    expect(chip).toHaveAccessibleDescription(
      "Unavailable: needs REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET",
    );
    expect(chip.title).toMatch(/^Reddit is unavailable: needs/);
    expect(chip.style.backgroundColor).toBe("");

    fireEvent.click(chip);
    fireEvent.keyDown(chip, { key: "Enter" });
    expect(onToggle).not.toHaveBeenCalled();
  });

  it("shows the description as a tooltip when available", () => {
    const so = toSourceConfigs(API_SOURCES)[2];
    render(<SourceToggle source={so} active onToggle={vi.fn()} />);
    expect(screen.getByRole("switch")).toHaveAttribute("title", "Programming Q&A");
    expect(screen.getByRole("switch")).not.toHaveAttribute("aria-disabled");
  });
});

vi.mock("@/components/ui/select", () => ({
  Select: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectContent: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectItem: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectTrigger: ({ children }: React.PropsWithChildren) => <div>{children}</div>,
  SelectValue: () => <span>Standard</span>,
}));

describe("SearchBar source selection", () => {
  beforeEach(() => apiFetch.mockResolvedValue(API_SOURCES));

  async function submit(onSubmit: ReturnType<typeof vi.fn>) {
    const textarea = screen.getByLabelText("Research query");
    await userEvent.type(textarea, "What is MVCC?");
    fireEvent.submit(textarea.closest("form")!);
    return onSubmit.mock.calls.at(-1)?.[1] as string[];
  }

  it("selects every available source, including plugins that load later", async () => {
    const onSubmit = vi.fn();
    render(<SearchBar onSubmit={onSubmit} />);
    await screen.findByRole("switch", { name: "Toggle Stack Overflow source" });

    expect(await submit(onSubmit)).toEqual(["duckduckgo", "stackoverflow"]);
  });

  it("lets the user switch sources off but keeps one", async () => {
    const onSubmit = vi.fn();
    render(<SearchBar onSubmit={onSubmit} />);
    const so = await screen.findByRole("switch", { name: "Toggle Stack Overflow source" });
    const ddg = screen.getByRole("switch", { name: "Toggle DuckDuckGo source" });

    fireEvent.click(so);
    expect(so).toHaveAttribute("aria-checked", "false");
    fireEvent.click(ddg); // the last selected source stays on
    expect(ddg).toHaveAttribute("aria-checked", "true");
    expect(await submit(onSubmit)).toEqual(["duckduckgo"]);

    fireEvent.click(so);
    expect(so).toHaveAttribute("aria-checked", "true");
  });
});

describe("ResearchComposer source chips", () => {
  beforeEach(() => apiFetch.mockResolvedValue(API_SOURCES));

  it("shows server sources, disables unavailable ones and submits the rest", async () => {
    const onSubmit = vi.fn();
    render(<ResearchComposer isStreaming={false} onSubmit={onSubmit} />);

    const so = await screen.findByRole("switch", { name: "Toggle Stack Overflow source" });
    expect(so).toHaveAttribute("aria-checked", "true");

    const reddit = screen.getByRole("switch", { name: "Toggle Reddit source" });
    expect(reddit).toHaveAttribute("aria-disabled", "true");
    expect(reddit).toHaveAttribute("aria-checked", "false");
    expect(reddit).toHaveAttribute("data-state", "unavailable");
    expect(reddit).toHaveAccessibleDescription(/Unavailable: needs REDDIT_CLIENT_ID/);
    fireEvent.click(reddit);
    expect(reddit).toHaveAttribute("aria-checked", "false");

    fireEvent.click(so);
    await userEvent.type(screen.getByLabelText("Research query"), "What is MVCC?{Enter}");
    expect(onSubmit).toHaveBeenCalledWith("What is MVCC?", ["duckduckgo"], "standard");
  });

  it("submits the chosen depth and explains a question that is too short", async () => {
    const onSubmit = vi.fn();
    render(<ResearchComposer isStreaming={false} onSubmit={onSubmit} />);
    await screen.findByRole("switch", { name: "Toggle Stack Overflow source" });

    const box = screen.getByLabelText("Research query");
    await userEvent.type(box, "ab{Enter}");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByText("Type at least 3 characters.")).toBeInTheDocument();
    expect(box).toHaveAttribute("aria-invalid", "true");

    fireEvent.click(screen.getByRole("radio", { name: "Deep" }));
    expect(screen.getByRole("radio", { name: "Deep" })).toHaveAttribute("aria-checked", "true");
    await userEvent.type(box, "c{Enter}");
    expect(onSubmit).toHaveBeenCalledWith("abc", ["duckduckgo", "stackoverflow"], "deep");
  });

  it("starts from the research defaults saved in Settings", async () => {
    window.localStorage.setItem(
      "sift:research-defaults",
      JSON.stringify({ depth: "deep", deselected: ["stackoverflow"] }),
    );
    try {
      const onSubmit = vi.fn();
      render(<ResearchComposer isStreaming={false} onSubmit={onSubmit} />);
      const so = await screen.findByRole("switch", { name: "Toggle Stack Overflow source" });
      expect(so).toHaveAttribute("aria-checked", "false");
      expect(screen.getByRole("radio", { name: "Deep" })).toHaveAttribute("aria-checked", "true");
      await userEvent.type(screen.getByLabelText("Research query"), "What is MVCC?{Enter}");
      expect(onSubmit).toHaveBeenCalledWith("What is MVCC?", ["duckduckgo"], "deep");
    } finally {
      window.localStorage.removeItem("sift:research-defaults");
    }
  });
});
