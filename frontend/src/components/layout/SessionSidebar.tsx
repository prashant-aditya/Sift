"use client";

import { useState, useMemo } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Search,
  MessageSquare,
  Archive,
  CalendarClock,
  Lightbulb,
  Loader2,
  Users,
  SearchX,
} from "lucide-react";
import {
  isToday,
  isYesterday,
  differenceInCalendarDays,
} from "date-fns";

import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { cn, formatRelativeTime } from "@/lib/utils";
import { ROUTES } from "@/lib/constants";
import { EmptyState } from "@/components/shared/EmptyState";
import type { Session } from "@/types/session";

/** Sessions shown at first, and added by each "Show more". */
const PAGE_SIZE = 100;

interface DateGroup {
  label: string;
  sessions: Session[];
}

function groupSessionsByDate(sessions: Session[]): DateGroup[] {
  const groups: Record<string, Session[]> = {
    Today: [],
    Yesterday: [],
    "This Week": [],
    Older: [],
  };

  for (const session of sessions) {
    const date = new Date(session.updated_at);
    if (isToday(date)) {
      groups["Today"].push(session);
    } else if (isYesterday(date)) {
      groups["Yesterday"].push(session);
    } else if (differenceInCalendarDays(new Date(), date) <= 7) {
      groups["This Week"].push(session);
    } else {
      groups["Older"].push(session);
    }
  }

  return (["Today", "Yesterday", "This Week", "Older"] as const)
    .filter((label) => groups[label].length > 0)
    .map((label) => ({
      label,
      sessions: groups[label].sort(
        (a, b) =>
          new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
      ),
    }));
}

interface SessionSidebarProps {
  sessions: Session[];
  isLoading: boolean;
  onArchive: (id: string) => void;
  onNavigate?: () => void;
  className?: string;
}

export function SessionSidebar({
  sessions,
  isLoading,
  onArchive,
  onNavigate,
  className,
}: SessionSidebarProps) {
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(PAGE_SIZE);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    const matches = q ? sessions.filter((s) => s.title.toLowerCase().includes(q)) : sessions;
    return [...matches].sort(
      (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
    );
  }, [sessions, search]);

  // Long histories: the newest PAGE_SIZE rows, more on request. Rendering a
  // thousand rows made typing in the filter slow; the Library lists them all.
  const shown = useMemo(() => filtered.slice(0, limit), [filtered, limit]);
  const groups = useMemo(() => groupSessionsByDate(shown), [shown]);
  const hidden = filtered.length - shown.length;

  return (
    <nav
      aria-label="Session history"
      className={cn("flex min-h-0 flex-col", className)}
    >
      <div className="relative px-0.5 pb-2">
        <Search className="pointer-events-none absolute left-3 top-[15px] size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input
          placeholder="Search sessions"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setLimit(PAGE_SIZE);
          }}
          className="h-[30px] rounded-[10px] border-border bg-surface-2 pl-8 text-[12px]"
          aria-label="Filter sessions"
        />
      </div>

      <ScrollArea className="min-h-0 flex-1 overflow-hidden">
        <div className="pb-2">
          {isLoading ? (
            <div className="flex flex-col gap-2 px-2.5">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="h-4 w-4/5" />
              ))}
            </div>
          ) : groups.length === 0 ? (
            <EmptyState
              compact
              className="mt-1 border-border bg-transparent"
              icon={search ? SearchX : MessageSquare}
              title={search ? "No matching sessions" : "No research yet"}
              description={
                search
                  ? "Try a different word from the question."
                  : "Your questions are saved here as you research."
              }
            />
          ) : (
            groups.map((group) => (
              <div key={group.label} className="mb-1.5">
                <h3 className="px-2.5 pb-0.5 pt-1.5 font-mono text-[10px] uppercase tracking-[0.06em] text-muted-foreground/90">
                  {group.label}
                </h3>
                <ul role="list">
                  {group.sessions.map((session) => (
                    <SessionItem
                      key={session.id}
                      session={session}
                      onArchive={onArchive}
                      onNavigate={onNavigate}
                    />
                  ))}
                </ul>
              </div>
            ))
          )}
          {!isLoading && hidden > 0 && (
            <button
              type="button"
              onClick={() => setLimit((n) => n + PAGE_SIZE)}
              className="mx-2.5 mt-1 rounded-md px-1 py-1 text-left text-[12px] text-muted-foreground underline-offset-4 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              Show {Math.min(hidden, PAGE_SIZE)} more ({hidden} not shown)
            </button>
          )}
        </div>
      </ScrollArea>
    </nav>
  );
}

interface SessionItemProps {
  session: Session;
  onArchive: (id: string) => void;
  onNavigate?: () => void;
}

function SessionItem({ session, onArchive, onNavigate }: SessionItemProps) {
  const [archiving, setArchiving] = useState(false);

  const handleArchive = async (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setArchiving(true);
    onArchive(session.id);
  };

  const pathname = usePathname();
  const current = pathname === ROUTES.session(session.id);

  return (
    <li>
      <Link
        href={ROUTES.session(session.id)}
        onClick={() => onNavigate?.()}
        aria-current={current ? "page" : undefined}
        className={cn(
          "group flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5",
          "text-left text-[12px] transition-colors",
          current
            ? "bg-card text-foreground"
            : "text-muted-foreground hover:bg-card/60 hover:text-foreground",
        )}
      >
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="truncate leading-snug">{session.title}</span>
          <span className="flex min-w-0 items-center gap-1.5 text-[10px] text-muted-foreground">
            <span className="truncate whitespace-nowrap">{formatRelativeTime(session.updated_at)}</span>
            {session.role && session.role !== "owner" && (
              <Badge variant="outline" className="h-4 gap-1 px-1.5 py-0 text-[10px] leading-none">
                <Users className="size-2.5" aria-hidden="true" />
                Shared
              </Badge>
            )}
            {session.tags?.includes("scheduled") && (
              <Badge variant="outline" className="h-4 gap-1 px-1.5 py-0 text-[10px] leading-none">
                <CalendarClock className="size-2.5" aria-hidden="true" />
                Scheduled
              </Badge>
            )}
            {session.tags?.includes("proactive") && (
              <Badge variant="outline" className="h-4 gap-1 px-1.5 py-0 text-[10px] leading-none">
                <Lightbulb className="size-2.5" aria-hidden="true" />
                Suggested
              </Badge>
            )}
          </span>
        </span>
        {/* Only the owner can archive. */}
        {(session.role ?? "owner") === "owner" && (
          <button
            type="button"
            onClick={handleArchive}
            disabled={archiving}
            className={cn(
              "shrink-0 rounded-md p-1 text-muted-foreground",
              "opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100",
              "hover:bg-destructive/10 hover:text-destructive",
              "focus-visible:opacity-100",
            )}
            aria-label={`Archive "${session.title}"`}
          >
            {archiving ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Archive className="size-3.5" />
            )}
          </button>
        )}
      </Link>
    </li>
  );
}
