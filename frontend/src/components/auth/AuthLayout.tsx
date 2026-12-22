import Link from "next/link";
import type { LucideIcon } from "lucide-react";
import { CircleCheck } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { Wordmark } from "@/components/shared/Wordmark";
import { cn } from "@/lib/utils";

const POINTS = [
  "Every session saved, searchable and shareable",
  "A knowledge graph that grows with each answer",
  "Scheduled research that tells you what changed",
];

/**
 * Sign-in and sign-up layout: the product promise on the left (wide
 * screens), the form on the right.
 */
export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-full flex-wrap bg-background">
      <section
        aria-label="About Sift"
        className="relative hidden flex-[1_1_520px] flex-col overflow-hidden border-r px-14 py-10 lg:flex"
      >
        <div
          aria-hidden="true"
          className="pointer-events-none absolute -right-[300px] -bottom-[160px] hidden size-[700px] rounded-full bg-[radial-gradient(circle_at_60%_40%,#121218_0%,#050507_62%)] shadow-[inset_30px_0_70px_-22px_rgba(196,167,255,0.45),-40px_0_140px_-50px_rgba(139,92,246,0.4)] dark:block"
        />
        <Link href="/" aria-label="Sift home" className="relative self-start rounded-md">
          <Wordmark size={28} />
        </Link>
        <div className="relative my-auto max-w-[520px] py-10">
          <p className="font-serif text-[64px] leading-[0.98] tracking-[-0.02em]">
            Knowledge,
            <br />
            <span className="bg-gradient-to-r from-[#5b21b6] via-[#7c3aed] to-[#8b5cf6] bg-clip-text pr-[0.06em] italic text-transparent dark:from-[#ede4ff] dark:via-[#c4a7ff] dark:to-[#8b5cf6]">
              connected.
            </span>
          </p>
          <ul className="mt-8 flex flex-col gap-3.5 text-sm text-foreground/85">
            {POINTS.map((p) => (
              <li key={p} className="flex gap-2.5">
                <CircleCheck className="size-[18px] shrink-0 text-success" aria-hidden="true" />
                {p}
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-muted-foreground">Self-hosted. Your research stays on your server.</p>
      </section>
      <div className="flex flex-[1_1_440px] flex-col items-center justify-center gap-8 px-6 py-10">
        <Link href="/" aria-label="Sift home" className="rounded-md lg:hidden">
          <Wordmark size={26} />
        </Link>
        {children}
      </div>
    </div>
  );
}

/** The glass card that holds the form. */
export function AuthCard({
  title,
  description,
  children,
  className,
}: {
  title: string;
  description: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("glass-panel flex w-full max-w-[400px] flex-col gap-[18px] p-8", className)}>
      <div>
        <h1 className="font-serif text-[34px] leading-[1.1] font-normal">{title}</h1>
        <p className="mt-2 text-sm leading-normal text-muted-foreground">{description}</p>
      </div>
      {children}
    </div>
  );
}

/** Label, an input with a leading icon, and its error. */
export function AuthField({
  id,
  label,
  icon: Icon,
  error,
  extra,
  ...input
}: ComponentProps<"input"> & {
  id: string;
  label: string;
  icon: LucideIcon;
  error?: string;
  extra?: ReactNode;
}) {
  const errorId = `${id}-error`;
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-center">
        <label htmlFor={id} className="text-[13px] font-medium">
          {label}
        </label>
        {extra}
      </div>
      <span
        className={cn(
          "flex h-11 items-center gap-2.5 rounded-xl border bg-surface-2 px-3.5 focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/50",
          error && "border-destructive",
        )}
      >
        <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        <input
          id={id}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          className="h-full min-w-0 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
          {...input}
        />
      </span>
      {error && (
        <p id={errorId} className="text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

export function AuthDivider() {
  return (
    <div aria-hidden="true" className="flex items-center gap-3 text-xs text-muted-foreground">
      <span className="h-px flex-1 bg-border" />
      or
      <span className="h-px flex-1 bg-border" />
    </div>
  );
}

export const authLinkClass = "rounded-sm font-medium text-orchid underline-offset-4 hover:underline";
export const authPrimaryClass =
  "inline-flex h-11 w-full items-center justify-center gap-2 rounded-xl bg-primary text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-60";
export const authSecondaryClass =
  "inline-flex h-11 w-full items-center justify-center gap-2.5 rounded-xl border border-foreground/25 bg-transparent text-sm font-medium transition-colors hover:bg-foreground/5 focus-visible:outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-60";
