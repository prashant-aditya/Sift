"use client";

import { useEffect, useSyncExternalStore } from "react";
import type { SkyScene } from "@/components/cosmic/sky";

let quietRequests = 0;
const listeners = new Set<() => void>();

function subscribe(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => listeners.delete(onChange);
}

function request(by: 1 | -1) {
  quietRequests += by;
  listeners.forEach((notify) => notify());
}

/** Calms the background while `active`, e.g. while an answer is on the home page. */
export function useQuietSky(active: boolean): void {
  useEffect(() => {
    if (!active) return;
    request(1);
    return () => request(-1);
  }, [active]);
}

/** The page's usual scene, unless something on it asked for the quiet one. */
export function useSkyScene(usual: SkyScene): SkyScene {
  const quiet = useSyncExternalStore(subscribe, () => quietRequests > 0, () => false);
  return quiet ? "quiet" : usual;
}
