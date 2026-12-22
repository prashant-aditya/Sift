"use client";

import { useEffect, useRef } from "react";

import type { Sky, SkyScene } from "@/components/cosmic/sky";
import { useReducedMotion } from "@/hooks/useReducedMotion";
import { cn } from "@/lib/utils";

/**
 * The app's backdrop: the page colour with the moving sky on it (sky.ts).
 * Decoration only: hidden from screen readers and never in the way of a click.
 * The drawing code loads after the page, so it doesn't delay the first paint.
 */
export function CosmicBackground({ scene }: { scene: SkyScene }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const skyRef = useRef<Sky | null>(null);
  const sceneRef = useRef(scene);
  const reducedMotion = useReducedMotion();

  useEffect(() => {
    sceneRef.current = scene;
    skyRef.current?.setScene(scene);
  }, [scene]);

  useEffect(() => {
    let cancelled = false;
    import("@/components/cosmic/sky")
      .then(({ startSky }) => {
        const canvas = canvasRef.current;
        if (cancelled || !canvas) return;
        skyRef.current = startSky(canvas, { scene: sceneRef.current, animate: !reducedMotion });
        canvas.dataset.ready = "true";
      })
      .catch(() => {
        // The page works without its backdrop.
      });
    return () => {
      cancelled = true;
      skyRef.current?.stop();
      skyRef.current = null;
    };
  }, [reducedMotion]);

  return (
    <div
      aria-hidden="true"
      data-cosmic={scene}
      className={cn(
        "pointer-events-none absolute inset-0 z-0 overflow-hidden",
        scene === "full" ? "bg-deep" : "bg-background",
      )}
    >
      <canvas
        ref={canvasRef}
        className="size-full opacity-0 transition-opacity duration-700 data-[ready=true]:opacity-100"
      />
    </div>
  );
}
