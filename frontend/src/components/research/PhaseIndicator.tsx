"use client";

import {
  BrainCircuit,
  Search,
  Cog,
  Sparkles,
  ListTree,
  Database,
  FileSearch,
  History,
  Route,
} from "lucide-react";
import type { ResearchPhase } from "@/types/research";
import type { LucideIcon } from "lucide-react";

interface PhaseIndicatorProps {
  phase: ResearchPhase;
  sourcesActive?: number;
  /**
   * Be a live region (default). Off when the parent keeps its own live region
   * around this, so screen readers hear each phase once.
   */
  announce?: boolean;
}

interface PhaseConfig {
  label: string;
  icon: LucideIcon;
}

const PHASE_CONFIGS: Record<string, PhaseConfig> = {
  planning: { label: "The research agent is planning its first step…", icon: Route },
  decomposing: { label: "Breaking your question into focused searches…", icon: BrainCircuit },
  decomposed: { label: "Planning the searches…", icon: ListTree },
  searching: { label: "Searching sources…", icon: Search },
  processing: { label: "Reading the results…", icon: Cog },
  storing: { label: "Indexing the passages…", icon: Database },
  retrieving: { label: "Comparing passages and ranking relevant evidence…", icon: FileSearch },
  cached: { label: "Reusing a recent answer…", icon: History },
  synthesizing: { label: "Writing the answer…", icon: Sparkles },
};

function getPhaseConfig(
  phase: ResearchPhase,
  sourcesActive?: number,
): PhaseConfig | null {
  const config = PHASE_CONFIGS[phase];
  if (!config) return null;

  if (phase === "searching" && sourcesActive) {
    return {
      ...config,
      label: `Searching ${sourcesActive} sources…`,
    };
  }

  return config;
}

export function PhaseIndicator({ phase, sourcesActive, announce = true }: PhaseIndicatorProps) {
  const config = getPhaseConfig(phase, sourcesActive);

  if (!config) return null;

  const Icon = config.icon;

  // The live region stays mounted while the phase changes (screen readers
  // announce changes to an existing region, not a newly inserted one); only
  // the inner row is replaced, to fade it in.
  return (
    <div
      role={announce ? "status" : undefined}
      aria-live={announce ? "polite" : undefined}
      aria-atomic={announce ? "true" : undefined}
      className="text-sm font-medium text-orchid"
    >
      <span
        key={phase}
        className="flex items-center gap-2 animate-in fade-in duration-200 motion-reduce:animate-none"
      >
        <Icon
          className="size-4 animate-pulse motion-reduce:animate-none"
          aria-hidden="true"
        />
        <span>{config.label}</span>
      </span>
    </div>
  );
}
