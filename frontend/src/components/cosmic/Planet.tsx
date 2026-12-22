import { cn } from "@/lib/utils";

/**
 * A dark planet with a violet lit edge (dark theme only). The edge sways
 * slowly, and the planet shifts a little against the pointer (`sky-shift`,
 * moved by sky.ts). Place it with `className`.
 */
export function Planet({ className }: { className?: string }) {
  return (
    <div aria-hidden="true" className={cn("sky-shift pointer-events-none absolute hidden dark:block", className)}>
      <div className="animate-planet-sway size-full rounded-full bg-[radial-gradient(circle_at_65%_40%,#121218_0%,#050507_62%)] shadow-[inset_30px_0_70px_-22px_rgba(196,167,255,0.45),-40px_0_140px_-50px_rgba(139,92,246,0.4)]" />
    </div>
  );
}

/** A thin orbit with two small moons going round it (dark theme only). */
export function Orbit({ className }: { className?: string }) {
  return (
    <div aria-hidden="true" className={cn("pointer-events-none absolute hidden dark:block", className)}>
      <div className="animate-orbit relative size-full rounded-full border border-[rgba(196,167,255,0.12)]">
        <span className="absolute -top-[3px] left-1/2 size-1.5 rounded-full bg-[#c4a7ff] shadow-[0_0_14px_3px_rgba(139,92,246,0.7)]" />
        <span className="absolute top-[78.9%] left-[90.8%] size-1 rounded-full bg-[#ede4ff] shadow-[0_0_10px_2px_rgba(139,92,246,0.5)]" />
      </div>
    </div>
  );
}
