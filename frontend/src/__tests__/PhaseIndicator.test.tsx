import { render, screen } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { PhaseIndicator } from "@/components/research/PhaseIndicator";
import type { ResearchPhase } from "@/types/research";

describe("PhaseIndicator", () => {
  it.each<[ResearchPhase, string]>([
    ["decomposing", "Breaking your question into focused searches…"],
    ["decomposed", "Planning the searches…"],
    ["searching", "Searching sources…"],
    ["processing", "Reading the results…"],
    ["storing", "Indexing the passages…"],
    ["retrieving", "Comparing passages and ranking relevant evidence…"],
    ["cached", "Reusing a recent answer…"],
    ["synthesizing", "Writing the answer…"],
  ])("announces the %s phase", (phase, label) => {
    render(<PhaseIndicator phase={phase} />);
    expect(screen.getByRole("status")).toHaveTextContent(label);
  });

  it("counts active sources while searching", () => {
    render(<PhaseIndicator phase="searching" sourcesActive={5} />);
    expect(screen.getByRole("status")).toHaveTextContent(
      "Searching 5 sources…",
    );
  });

  it.each<ResearchPhase>(["idle", "complete", "error"])(
    "renders nothing when %s",
    (phase) => {
      const { container } = render(<PhaseIndicator phase={phase} />);
      expect(container).toBeEmptyDOMElement();
    },
  );
});
