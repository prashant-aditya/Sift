"use client";

import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "@/lib/api";
import { SOURCES, SOURCE_MAP, type SourceConfig } from "@/lib/constants";
import { shouldUseMock } from "@/lib/mock-sse";
import { Globe } from "lucide-react";

/** One entry of `GET /api/v1/sources`. */
export type ApiSource = {
  name: string;
  display_name?: string;
  description?: string;
  kind?: "builtin" | "plugin";
  available?: boolean;
  unavailable_reason?: string | null;
};

// Display names from the last GET /sources, for places that only have a
// source id (e.g. the live progress pills for plugin sources).
const serverDisplayNames = new Map<string, string>();

export function sourceDisplayName(name: string): string | undefined {
  return SOURCE_MAP[name]?.displayName ?? serverDisplayNames.get(name);
}

export function normalizeSourceName(name: string): string {
  const n = name.trim().toLowerCase();
  if (n === "ddg") return "duckduckgo";
  if (n === "hn") return "hackernews";
  if (n === "wiki") return "wikipedia";
  return n;
}

function genericSourceConfig(name: string, displayName?: string): SourceConfig {
  const label =
    displayName ??
    name
      .split(/[_-]/g)
      .filter(Boolean)
      .map((p) => p.charAt(0).toUpperCase() + p.slice(1))
      .join(" ");

  return {
    name,
    displayName: label,
    icon: Globe,
    color: "#64748b",
    bgClass: "bg-slate-500",
    textClass: "text-slate-500",
    borderClass: "border-slate-500",
  };
}

/**
 * Merge the server's source list with the client's styles (icon, colour).
 * Known sources keep their short display name; plugins get a generic style
 * and the server's name.
 */
export function toSourceConfigs(apiSources: ApiSource[]): SourceConfig[] {
  const seen = new Set<string>();
  const mapped: SourceConfig[] = [];
  for (const s of apiSources) {
    if (!s?.name) continue;
    const name = normalizeSourceName(s.name);
    if (seen.has(name)) continue;
    seen.add(name);
    const style =
      SOURCE_MAP[name] ?? genericSourceConfig(name, s.display_name ?? undefined);
    mapped.push({
      ...style,
      available: s.available ?? true,
      unavailableReason: s.available === false ? (s.unavailable_reason ?? null) : null,
      description: s.description || undefined,
      kind: s.kind,
    });
  }
  return mapped;
}

export function useSources(): {
  sources: SourceConfig[];
  isLoading: boolean;
  error: string | null;
} {
  const mock = shouldUseMock();
  const [apiSources, setApiSources] = useState<ApiSource[] | null>(null);
  const [isLoading, setIsLoading] = useState(!mock);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (mock) return;
    let cancelled = false;

    apiFetch<ApiSource[]>("/api/v1/sources")
      .then((res) => {
        if (cancelled) return;
        const list = Array.isArray(res) ? res : null;
        for (const s of list ?? []) {
          if (s?.name && s.display_name) {
            serverDisplayNames.set(normalizeSourceName(s.name), s.display_name);
          }
        }
        setApiSources(list);
        setError(null);
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        setApiSources(null);
        setError(e instanceof Error ? e.message : "Failed to load sources");
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [mock]);

  const sources = useMemo(() => {
    // Mock mode, or the list could not be loaded: offer the built-ins and
    // let the server report per-source errors during research.
    if (!apiSources || apiSources.length === 0) return SOURCES;
    const mapped = toSourceConfigs(apiSources);
    return mapped.length > 0 ? mapped : SOURCES;
  }, [apiSources]);

  return { sources, isLoading, error };
}
