"use client";

import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { ArrowRight, Loader2, Search } from "lucide-react";

import { useSources } from "@/hooks/useSources";
import { cn } from "@/lib/utils";
import type { ResearchDepth } from "@/types/research";

export const MIN_QUERY_CHARS = 3;
export const MAX_QUERY_CHARS = 2000;
const CHAR_COUNT_THRESHOLD = 1900;

/** Icon colours from the design board; plugins use the muted colour. */
const SOURCE_TINT: Record<string, string> = {
  duckduckgo: "text-[#d9703f] dark:text-[#ee8a5e]",
  wikipedia: "text-foreground",
  hackernews: "text-[#c76a12] dark:text-[#f29a4a]",
  arxiv: "text-[#3f5bd9] dark:text-[#9db2ff]",
  reddit: "text-[#d9541f] dark:text-[#f4845a]",
  stackoverflow: "text-[#b7791f] dark:text-[#f2b061]",
};

const DEPTHS: { value: ResearchDepth; label: string; hint: string }[] = [
  { value: "quick", label: "Quick", hint: "A fast answer from fewer sources" },
  { value: "standard", label: "Standard", hint: "Balanced depth and speed" },
  { value: "deep", label: "Deep", hint: "More searches and more passages" },
];

interface ResearchComposerProps {
  isStreaming: boolean;
  onSubmit: (query: string, sources: string[], depth: ResearchDepth) => void;
  /** Controlled question text (e.g. filled by example prompts). */
  query?: string;
  onQueryChange?: (query: string) => void;
  className?: string;
}

/**
 * The research composer: question, sources to search, depth and the
 * Research action. Sources come from GET /sources; unavailable ones are
 * shown disabled with the server's reason.
 */
export function ResearchComposer({
  isStreaming,
  onSubmit,
  query: controlled,
  onQueryChange,
  className,
}: ResearchComposerProps) {
  const [ownQuery, setOwnQuery] = useState(() => {
    if (typeof window === "undefined") return "";
    const q = new URL(window.location.href).searchParams.get("q");
    return q ? q.slice(0, MAX_QUERY_CHARS) : "";
  });
  const query = controlled ?? ownQuery;
  const setQuery = useCallback(
    (q: string) => {
      setOwnQuery(q);
      onQueryChange?.(q);
    },
    [onQueryChange],
  );

  const { sources } = useSources();
  const availableSources = useMemo(
    () => sources.filter((s) => s.available !== false).map((s) => s.name),
    [sources],
  );
  // Track what the user switched off, so sources that load later (plugins)
  // start selected.
  const [deselected, setDeselected] = useState<Set<string>>(() => new Set());
  const activeSources = useMemo(() => {
    const selected = availableSources.filter((n) => !deselected.has(n));
    return selected.length > 0 ? selected : availableSources;
  }, [availableSources, deselected]);
  const [depth, setDepth] = useState<ResearchDepth>("standard");
  const [touched, setTouched] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const hintId = useId();

  const trimmed = query.trim();
  const tooShort = trimmed.length > 0 && trimmed.length < MIN_QUERY_CHARS;
  const canSubmit =
    trimmed.length >= MIN_QUERY_CHARS && activeSources.length > 0 && !isStreaming;

  // Grow with the text, up to about six lines.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [query]);

  const toggleSource = useCallback(
    (name: string) => {
      if (!availableSources.includes(name)) return;
      setDeselected((prev) => {
        const next = new Set(prev);
        if (next.has(name)) {
          next.delete(name);
        } else if (activeSources.length > 1) {
          // Keep at least one source selected.
          next.add(name);
        }
        return next;
      });
    },
    [availableSources, activeSources.length],
  );

  const submit = useCallback(() => {
    setTouched(true);
    if (!canSubmit) return;
    onSubmit(trimmed, activeSources, depth);
  }, [canSubmit, onSubmit, trimmed, activeSources, depth]);

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
    }
  };

  const charCount = query.length;

  return (
    <form
      role="search"
      aria-label="Start a research"
      onSubmit={handleSubmit}
      className={cn("flex w-full flex-col gap-3.5", className)}
    >
      <div className="glass-panel flex flex-col gap-3.5 p-4 text-left">
        <label className="flex items-start gap-3 px-1 pt-1.5">
          <Search className="mt-1 size-[18px] shrink-0 text-muted-foreground" aria-hidden="true" />
          <textarea
            ref={textareaRef}
            rows={2}
            value={query}
            maxLength={MAX_QUERY_CHARS}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="What would you like to research? e.g. How do Raft and Paxos differ in practice?"
            aria-label="Research query"
            aria-describedby={hintId}
            aria-invalid={touched && tooShort ? true : undefined}
            className="min-h-12 flex-1 resize-none border-0 bg-transparent text-base leading-relaxed text-foreground outline-none placeholder:text-muted-foreground focus-visible:outline-none"
          />
        </label>

        <div className="flex flex-wrap items-center gap-2.5 border-t border-border/70 pt-3.5">
          <div
            role="radiogroup"
            aria-label="Research depth"
            className="inline-flex gap-0.5 rounded-full border border-border bg-foreground/[0.04] p-[3px]"
          >
            {DEPTHS.map((d) => (
              <button
                key={d.value}
                type="button"
                role="radio"
                aria-checked={depth === d.value}
                title={d.hint}
                onClick={() => setDepth(d.value)}
                disabled={isStreaming}
                className={cn(
                  "h-7 rounded-full px-3 text-xs font-medium transition-colors",
                  depth === d.value
                    ? "bg-raised text-foreground"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {d.label}
              </button>
            ))}
          </div>

          <span
            id={hintId}
            aria-live="polite"
            className={cn(
              "min-w-0 flex-1 text-xs",
              touched && tooShort ? "text-warning" : "text-muted-foreground",
            )}
          >
            {touched && tooShort
              ? `Type at least ${MIN_QUERY_CHARS} characters.`
              : charCount > CHAR_COUNT_THRESHOLD
                ? `${charCount}/${MAX_QUERY_CHARS}`
                : <span className="hidden font-mono text-[11px] sm:inline">Enter to research · Shift+Enter for a new line</span>}
          </span>

          <button
            type="submit"
            disabled={!canSubmit}
            aria-busy={isStreaming || undefined}
            className={cn(
              "ml-auto inline-flex h-10 items-center gap-2 rounded-full bg-primary px-5 text-sm font-medium text-primary-foreground transition-colors",
              "hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-50",
            )}
          >
            {isStreaming ? (
              <Loader2 className="size-4 animate-spin" aria-hidden="true" />
            ) : null}
            Research
            {!isStreaming && <ArrowRight className="size-4" aria-hidden="true" />}
          </button>
        </div>
      </div>

      <div
        id="sources"
        role="group"
        aria-label="Sources"
        className="flex flex-wrap justify-center gap-2"
      >
        {sources.map((s) => {
          const Icon = s.icon;
          const unavailable = s.available === false;
          const reason = s.unavailableReason || "not available on this server";
          const on = !unavailable && activeSources.includes(s.name);
          const reasonId = `src-reason-${s.name}`;
          return (
            <button
              key={s.name}
              type="button"
              role="switch"
              aria-checked={on}
              aria-label={`Toggle ${s.displayName} source`}
              aria-disabled={unavailable || undefined}
              aria-describedby={unavailable ? reasonId : undefined}
              title={unavailable ? `${s.displayName} is unavailable: ${reason}` : s.description}
              onClick={() => toggleSource(s.name)}
              disabled={isStreaming}
              data-state={unavailable ? "unavailable" : on ? "on" : "off"}
              className={cn(
                "inline-flex h-8 items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors",
                unavailable
                  ? "cursor-not-allowed border-dashed border-border text-muted-foreground/70"
                  : on
                    ? "border-primary/60 bg-primary/10 text-foreground"
                    : "border-border bg-transparent text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon
                className={cn("size-3.5", unavailable || !on ? "opacity-60" : SOURCE_TINT[s.name] ?? "text-orchid")}
                aria-hidden="true"
              />
              {s.displayName}
              {unavailable && (
                <span id={reasonId} className="sr-only">
                  Unavailable: {reason}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </form>
  );
}
