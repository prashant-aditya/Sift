import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Globe } from "lucide-react";

import {
  DEFAULT_RESEARCH_DEFAULTS,
  parseResearchDefaults,
  saveResearchDefaults,
  useResearchDefaults,
} from "@/lib/preferences";
import { formatDuration, percentChange, activityPeak } from "@/components/dashboard/format";
import { SourceChip } from "@/components/shared/SourceChip";
import { Segmented } from "@/components/shared/Segmented";
import type { SourceConfig } from "@/lib/constants";

const source = (over: Partial<SourceConfig> = {}): SourceConfig => ({
  name: "duckduckgo",
  displayName: "DuckDuckGo",
  icon: Globe,
  color: "#f97316",
  bgClass: "",
  textClass: "",
  borderClass: "",
  ...over,
});

describe("research defaults", () => {
  it("parses saved values and falls back on anything malformed", () => {
    expect(parseResearchDefaults(null)).toEqual(DEFAULT_RESEARCH_DEFAULTS);
    expect(parseResearchDefaults("not json")).toEqual(DEFAULT_RESEARCH_DEFAULTS);
    expect(parseResearchDefaults('{"depth":"huge","deselected":["arxiv",3]}')).toEqual({
      depth: "standard",
      deselected: ["arxiv"],
    });
    expect(parseResearchDefaults('{"depth":"quick","deselected":[]}').depth).toBe("quick");
  });

  it("updates every reader when saved", () => {
    const { result } = renderHook(() => useResearchDefaults());
    expect(result.current.depth).toBe("standard");
    act(() => saveResearchDefaults({ depth: "deep", deselected: ["reddit"] }));
    expect(result.current).toEqual({ depth: "deep", deselected: ["reddit"] });
    act(() => window.localStorage.removeItem("sift:research-defaults"));
  });
});

describe("dashboard number formatting", () => {
  it("formats durations as ms or seconds", () => {
    expect(formatDuration(180)).toBe("180 ms");
    expect(formatDuration(8500)).toBe("8.5 s");
    expect(formatDuration(38_000)).toBe("38 s");
    expect(formatDuration(undefined)).toBe("—");
  });

  it("computes change only when there is a base", () => {
    expect(percentChange(100, 112)).toBe(12);
    expect(percentChange(0, 5)).toBeNull();
    expect(activityPeak([{ week: "2026-W50", queries: 3 }, { week: "2026-W51", queries: 9 }])).toBe(
      "Peak 9 · W51",
    );
    expect(activityPeak([])).toBeNull();
  });
});

describe("SourceChip", () => {
  it("toggles as a checkbox in forms", () => {
    const onToggle = vi.fn();
    render(<SourceChip source={source()} role="checkbox" checked={false} onToggle={onToggle} />);
    const chip = screen.getByRole("checkbox", { name: "DuckDuckGo source" });
    expect(chip).toHaveAttribute("aria-checked", "false");
    fireEvent.click(chip);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it("can't be turned on when the server says it's unavailable", () => {
    const onToggle = vi.fn();
    render(
      <SourceChip
        source={source({ name: "reddit", displayName: "Reddit", available: false, unavailableReason: "needs API keys" })}
        checked
        onToggle={onToggle}
      />,
    );
    const chip = screen.getByRole("switch", { name: "Reddit source" });
    expect(chip).toHaveAttribute("aria-checked", "false");
    expect(chip).toHaveAttribute("aria-disabled", "true");
    expect(chip).toHaveAccessibleDescription("Unavailable: needs API keys");
    fireEvent.click(chip);
    expect(onToggle).not.toHaveBeenCalled();
  });
});

describe("Segmented", () => {
  it("is a radio group that arrow keys move through", () => {
    const onChange = vi.fn();
    render(
      <Segmented
        label="Frequency"
        value="daily"
        onChange={onChange}
        options={[
          { value: "daily", label: "Daily" },
          { value: "weekly", label: "Weekly" },
        ]}
      />,
    );
    const group = screen.getByRole("radiogroup", { name: "Frequency" });
    expect(group).toBeInTheDocument();
    const daily = screen.getByRole("radio", { name: "Daily" });
    expect(daily).toHaveAttribute("aria-checked", "true");
    expect(daily).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("radio", { name: "Weekly" })).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(daily, { key: "ArrowRight" });
    expect(onChange).toHaveBeenCalledWith("weekly");
    fireEvent.click(screen.getByRole("radio", { name: "Weekly" }));
    expect(onChange).toHaveBeenLastCalledWith("weekly");
  });
});
