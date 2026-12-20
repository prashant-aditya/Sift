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
import { cn } from "@/lib/utils";
import type { ResearchPhase } from "@/types/research";
import type { LucideIcon } from "lucide-react";

interface PhaseIndicatorProps {
  phase: ResearchPhase;
  sourcesActive?: number;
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

export function PhaseIndicator({ phase, sourcesActive }: PhaseIndicatorProps) {
  const config = getPhaseConfig(phase, sourcesActive);

  if (!config) return null;

  const Icon = config.icon;

  return (
    <div
      key={phase}
      role="status"
      aria-live="polite"
      aria-atomic="true"
      className={cn(
        "flex items-center gap-2 text-sm font-medium text-orchid",
        "animate-in fade-in duration-200 motion-reduce:animate-none",
      )}
    >
      <Icon
        className="size-4 animate-pulse motion-reduce:animate-none"
        aria-hidden="true"
      />
      <span>{config.label}</span>
    </div>
  );
}
