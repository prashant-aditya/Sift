"use client";

import { useState, useCallback, type KeyboardEvent } from "react";
import { Send, Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ResearchDepth } from "@/types/research";

interface FollowUpInputProps {
  sessionId: string;
  isStreaming: boolean;
  onSubmit: (query: string) => void;
  /** The depth follow-ups run at; named in the field unless standard. */
  depth?: ResearchDepth;
}

export function FollowUpInput({
  sessionId,
  isStreaming,
  onSubmit,
  depth,
}: FollowUpInputProps) {
  const [query, setQuery] = useState("");

  const handleSubmit = useCallback(() => {
    const trimmed = query.trim();
    if (!trimmed || isStreaming) return;
    onSubmit(trimmed);
    setQuery("");
  }, [query, isStreaming, onSubmit]);

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLInputElement>) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        handleSubmit();
      }
    },
    [handleSubmit],
  );

  const isDisabled = isStreaming;
  const canSend = query.trim().length > 0 && !isStreaming;

  return (
    <div
      className={cn(
        "flex items-center gap-2 rounded-[18px] border bg-card p-2 pl-3 shadow-[0_12px_40px_-12px_rgba(0,0,0,0.55)]",
        // The input has no ring of its own; the box shows focus (an outline keeps the shadow).
        "has-[input:focus-visible]:border-ring has-[input:focus-visible]:outline-2 has-[input:focus-visible]:outline-offset-2 has-[input:focus-visible]:outline-ring",
        isDisabled && "opacity-60",
      )}
      data-session-id={sessionId}
    >
      <label htmlFor="follow-up-input" className="sr-only">
        Follow-up question
      </label>
      <Input
        id="follow-up-input"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={
          depth && depth !== "standard"
            ? `Ask a follow-up question · ${depth === "deep" ? "Deep" : "Quick"} research`
            : "Ask a follow-up question…"
        }
        disabled={isDisabled}
        className="h-10 border-0 bg-transparent text-[15px] shadow-none focus-visible:ring-0 dark:bg-transparent"
      />
      <Button
        size="icon"
        onClick={handleSubmit}
        disabled={!canSend}
        className="size-10 shrink-0 rounded-full"
        aria-label="Send follow-up question"
      >
        {isStreaming ? (
          <Loader2 className="size-4 animate-spin" aria-hidden="true" />
        ) : (
          <Send className="size-4" aria-hidden="true" />
        )}
      </Button>
    </div>
  );
}
