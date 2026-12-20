"use client";

import { useMemo, useSyncExternalStore } from "react";
import type { ResearchDepth } from "@/types/research";

/**
 * Research defaults, saved in this browser: the depth new research starts
 * with and the sources switched off. Storing what's off (not what's on)
 * keeps sources added later, such as plugins, on by default.
 */
export interface ResearchDefaults {
  depth: ResearchDepth;
  deselected: string[];
}

const KEY = "sift:research-defaults";
const EVENT = "sift:research-defaults";
const DEPTHS: ResearchDepth[] = ["quick", "standard", "deep"];

export const DEFAULT_RESEARCH_DEFAULTS: ResearchDefaults = { depth: "standard", deselected: [] };

export function parseResearchDefaults(raw: string | null): ResearchDefaults {
  if (!raw) return DEFAULT_RESEARCH_DEFAULTS;
  try {
    const value = JSON.parse(raw) as Partial<ResearchDefaults>;
    return {
      depth: DEPTHS.includes(value.depth as ResearchDepth)
        ? (value.depth as ResearchDepth)
        : "standard",
      deselected: Array.isArray(value.deselected)
        ? value.deselected.filter((s): s is string => typeof s === "string")
        : [],
    };
  } catch {
    return DEFAULT_RESEARCH_DEFAULTS;
  }
}

function readRaw(): string | null {
  try {
    return window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("storage", onChange);
  window.addEventListener(EVENT, onChange);
  return () => {
    window.removeEventListener("storage", onChange);
    window.removeEventListener(EVENT, onChange);
  };
}

export function saveResearchDefaults(defaults: ResearchDefaults): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(defaults));
  } catch {
    // Storage full or blocked: the defaults just don't persist.
  }
  window.dispatchEvent(new Event(EVENT));
}

/** The saved defaults; standard depth and every source until the browser has loaded them. */
export function useResearchDefaults(): ResearchDefaults {
  const raw = useSyncExternalStore(subscribe, readRaw, () => null);
  return useMemo(() => parseResearchDefaults(raw), [raw]);
}
