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
import { SourceChip } from "@/components/shared/SourceChip";
import { useResearchDefaults } from "@/lib/preferences";
import { cn } from "@/lib/utils";
import type { ResearchDepth } from "@/types/research";

export const MIN_QUERY_CHARS = 3;
export const MAX_QUERY_CHARS = 2000;
const CHAR_COUNT_THRESHOLD = 1900;

const DEPTHS: { value: ResearchDepth; label: string; hint: string }[] = [
  { value: "quick", label: "Quick", hint: "A fast answer from fewer sources" },
  { value: "standard", label: "Standard", hint: "Balanced depth and speed" },
  { value: "deep", label: "Deep", hint: "An agent plans, searches and checks its work" },
];

interface ResearchComposerProps {
  isStreaming: boolean;
  onSubmit: (query: string, sources: string[], depth: ResearchDepth) => void;
  /** Controlled question text (e.g. filled by example prompts). */
  query?: string;
  onQueryChange?: (query: string) => void;
  /** Depth asked for by a link (`/?depth=deep`); used until the person picks one. */
  linkedDepth?: ResearchDepth;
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
  linkedDepth,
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
  // start selected. Until they change something, the saved defaults apply.
  const defaults = useResearchDefaults();
  const [ownDeselected, setDeselected] = useState<Set<string> | null>(null);
  const deselected = useMemo(
    () => ownDeselected ?? new Set(defaults.deselected),
    [ownDeselected, defaults.deselected],
  );
  const activeSources = useMemo(() => {
    const selected = availableSources.filter((n) => !deselected.has(n));
    return selected.length > 0 ? selected : availableSources;
  }, [availableSources, deselected]);
  const [ownDepth, setDepth] = useState<ResearchDepth | null>(null);
  const depth = ownDepth ?? linkedDepth ?? defaults.depth;
  const [touched, setTouched] = useState(false);

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const depthRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const hintId = useId();

  // Radio group: one tab stop (the selected depth); arrow keys move the choice.
  const onDepthKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step =
      e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (index + step + DEPTHS.length) % DEPTHS.length;
    setDepth(DEPTHS[next].value);
    depthRefs.current[next]?.focus();
  };

  const trimmed = query.trim();
  const tooShort = trimmed.length > 0 && trimmed.length < MIN_QUERY_CHARS;
  const canSubmit =
    trimmed.length >= MIN_QUERY_CHARS && activeSources.length > 0 && !isStreaming;

  // On a slow connection people type before the page's code has loaded. Those
  // key presses never reached onChange, so take over the text in the box.
  useEffect(() => {
    const typed = textareaRef.current?.value ?? "";
    if (typed && !query) setQuery(typed.slice(0, MAX_QUERY_CHARS));
    // Only once, when the page takes over the server's HTML.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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
      setDeselected(() => {
        const next = new Set(deselected);
        if (next.has(name)) {
          next.delete(name);
        } else if (activeSources.length > 1) {
          // Keep at least one source selected.
          next.add(name);
        }
        return next;
      });
    },
    [availableSources, activeSources.length, deselected],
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
      {/* The question box has no outline of its own: the panel shows focus (an
          outline, so the panel's glass shadow stays). */}
      <div className="glass-panel flex flex-col gap-3.5 p-4 text-left has-[textarea:focus-visible]:border-ring has-[textarea:focus-visible]:outline-2 has-[textarea:focus-visible]:outline-offset-2 has-[textarea:focus-visible]:outline-ring">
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
            {DEPTHS.map((d, i) => (
              <button
                key={d.value}
                ref={(el) => {
                  depthRefs.current[i] = el;
                }}
                type="button"
                role="radio"
                aria-checked={depth === d.value}
                tabIndex={depth === d.value ? 0 : -1}
                title={d.hint}
                onClick={() => setDepth(d.value)}
                onKeyDown={(e) => onDepthKeyDown(e, i)}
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
        {sources.map((s) => (
          <SourceChip
            key={s.name}
            source={s}
            label={`Toggle ${s.displayName} source`}
            checked={activeSources.includes(s.name)}
            onToggle={() => toggleSource(s.name)}
            disabled={isStreaming}
          />
        ))}
      </div>
    </form>
  );
}
