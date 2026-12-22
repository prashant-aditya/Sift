"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  Archive,
  CalendarClock,
  ChevronRight,
  Library as LibraryIcon,
  Lightbulb,
  Loader2,
  Network,
  Plus,
  Search,
  SearchX,
  Users,
} from "lucide-react";

import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { EmptyState } from "@/components/shared/EmptyState";
import { useSession } from "@/hooks/useSession";
import { ROUTES } from "@/lib/constants";
import { cn, formatDate, formatRelativeTime } from "@/lib/utils";
import type { Session } from "@/types/session";

type View = "all" | "scheduled" | "shared";
type Sort = "updated" | "created" | "oldest" | "title";

const VIEWS: { value: View; label: string }[] = [
  { value: "all", label: "All" },
  { value: "scheduled", label: "Scheduled" },
  { value: "shared", label: "Shared with me" },
];

const SORTS: { value: Sort; label: string }[] = [
  { value: "updated", label: "Recently updated" },
  { value: "created", label: "Recently created" },
  { value: "oldest", label: "Oldest first" },
  { value: "title", label: "Title A–Z" },
];

const isShared = (s: Session) => (s.role ?? "owner") !== "owner";
const isScheduled = (s: Session) => Boolean(s.tags?.includes("scheduled"));
/** Started from a proactive suggestion. */
const isSuggested = (s: Session) => Boolean(s.tags?.includes("proactive"));

function sortSessions(list: Session[], sort: Sort): Session[] {
  const by = {
    updated: (a: Session, b: Session) => +new Date(b.updated_at) - +new Date(a.updated_at),
    created: (a: Session, b: Session) => +new Date(b.created_at) - +new Date(a.created_at),
    oldest: (a: Session, b: Session) => +new Date(a.created_at) - +new Date(b.created_at),
    title: (a: Session, b: Session) => a.title.localeCompare(b.title),
  }[sort];
  return [...list].sort(by);
}

function Tags({ session }: { session: Session }) {
  const tags: { label: string; icon: typeof Users; accent?: boolean }[] = [];
  if (isScheduled(session)) tags.push({ label: "Scheduled", icon: CalendarClock, accent: true });
  if (isSuggested(session)) tags.push({ label: "Suggested", icon: Lightbulb, accent: true });
  if (isShared(session)) tags.push({ label: `Shared · ${session.role}`, icon: Users });
  for (const t of session.tags ?? []) {
    if (t !== "scheduled" && t !== "proactive") tags.push({ label: t.charAt(0).toUpperCase() + t.slice(1), icon: LibraryIcon });
  }
  if (tags.length === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex flex-wrap gap-1.5">
      {tags.map(({ label, icon: Icon, accent }) => (
        <span
          key={label}
          className={cn(
            "inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px]",
            accent ? "border-primary/50 text-orchid" : "border-border text-foreground",
          )}
        >
          <Icon className="size-3" aria-hidden="true" />
          {label}
        </span>
      ))}
    </span>
  );
}

function ArchiveButton({ session, onArchive }: { session: Session; onArchive: (id: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  if (isShared(session)) return null;
  return (
    <button
      type="button"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await onArchive(session.id);
        } finally {
          setBusy(false);
        }
      }}
      aria-label={`Archive "${session.title}"`}
      className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
    >
      {busy ? <Loader2 className="size-3.5 animate-spin" aria-hidden="true" /> : <Archive className="size-3.5" aria-hidden="true" />}
    </button>
  );
}

export default function LibraryPage() {
  const { sessions, isLoading, error, archiveSession } = useSession();
  const [query, setQuery] = useState("");
  const [view, setView] = useState<View>("all");
  const [sort, setSort] = useState<Sort>("updated");

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = sessions.filter((s) => {
      if (view === "scheduled" && !isScheduled(s)) return false;
      if (view === "shared" && !isShared(s)) return false;
      return !q || s.title.toLowerCase().includes(q);
    });
    return sortSessions(filtered, sort);
  }, [sessions, query, view, sort]);

  const recent = useMemo(() => sortSessions(sessions, "updated").slice(0, 3), [sessions]);
  const stats = [
    { n: sessions.length, label: "Sessions" },
    { n: sessions.filter(isScheduled).length, label: "Scheduled briefings" },
    { n: sessions.filter(isShared).length, label: "Shared with you" },
  ];

  return (
    <div className="mx-auto flex max-w-[1180px] flex-col gap-8 px-5 py-8 sm:px-8">
      <header className="flex flex-wrap items-end gap-4">
        <div className="min-w-0 flex-1">
          <h1 className="font-serif text-[clamp(32px,4vw,44px)] font-normal leading-tight">Your research</h1>
          <p className="mt-2 text-sm text-muted-foreground">
            Every session you&apos;ve saved, newest first. Search, filter and reopen any of them.
          </p>
        </div>
        <Link
          href={ROUTES.home}
          className="inline-flex h-9 items-center gap-2 rounded-full bg-primary px-4 text-[13px] font-medium text-primary-foreground hover:bg-primary/90"
        >
          <Plus className="size-4" aria-hidden="true" />
          New research
        </Link>
      </header>

      <section aria-label="Library at a glance" className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {stats.map((s) => (
          <div key={s.label} data-spotlight className="rounded-[16px] border border-border bg-card px-5 py-4">
            <p className="font-serif text-4xl leading-none">{isLoading ? "–" : s.n}</p>
            <p className="mt-2 text-[13px] text-muted-foreground">{s.label}</p>
          </div>
        ))}
      </section>

      {!isLoading && recent.length > 0 && (
        <section aria-labelledby="recent-h" className="flex flex-col gap-3">
          <h2 id="recent-h" className="text-[15px] font-semibold">Recent</h2>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            {recent.map((s) => (
              <Link
                key={s.id}
                href={ROUTES.session(s.id)}
                data-spotlight
                className="hover-lift flex flex-col gap-2.5 rounded-[16px] border border-border bg-card px-5 py-4 hover:border-muted-foreground/40"
              >
                <span className="meta-label !text-[10px]">
                  {isScheduled(s)
                    ? "Scheduled"
                    : isSuggested(s)
                      ? "Suggested"
                      : isShared(s)
                        ? "Shared"
                        : "Research"}
                </span>
                <span className="line-clamp-2 text-[15px] font-medium leading-snug">{s.title}</span>
                <span className="text-xs text-muted-foreground">Updated {formatRelativeTime(s.updated_at)}</span>
              </Link>
            ))}
          </div>
        </section>
      )}

      <section aria-labelledby="all-h" className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="all-h" className="mr-2 text-[15px] font-semibold">All sessions</h2>
          <div role="group" aria-label="Show" className="flex flex-wrap gap-1.5">
            {VIEWS.map((v) => (
              <button
                key={v.value}
                type="button"
                aria-pressed={view === v.value}
                onClick={() => setView(v.value)}
                className={cn(
                  "h-8 rounded-full border px-3 text-xs font-medium transition-colors",
                  view === v.value
                    ? "border-primary/50 bg-primary/10 text-orchid"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                {v.label}
              </button>
            ))}
          </div>
          <div className="ml-auto flex w-full flex-wrap gap-2 sm:w-auto">
            <label className="relative min-w-0 basis-full sm:w-64 sm:basis-auto sm:flex-none">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Search sessions"
                aria-label="Search sessions"
                className="h-9 rounded-[12px] bg-surface-2 pl-9"
              />
            </label>
            <Select items={SORTS} value={sort} onValueChange={(v) => setSort((v as Sort) ?? "updated")}>
              <SelectTrigger className="h-9 w-[190px]" aria-label="Sort sessions">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {SORTS.map((s) => (
                  <SelectItem key={s.value} value={s.value}>
                    {s.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        {isLoading ? (
          <div className="flex flex-col gap-2 rounded-[16px] border border-border bg-card p-4" role="status" aria-label="Loading sessions">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-9 w-full" />
            ))}
          </div>
        ) : error ? (
          <EmptyState icon={SearchX} title="Couldn't load your sessions" description={error} />
        ) : shown.length === 0 ? (
          <EmptyState
            icon={sessions.length === 0 ? LibraryIcon : SearchX}
            title={sessions.length === 0 ? "No research yet" : "No sessions match"}
            description={
              sessions.length === 0
                ? "Ask your first question; every session is saved here."
                : "Try another word, or show all sessions."
            }
            action={
              sessions.length === 0 ? (
                <Link href={ROUTES.home} className="text-sm text-orchid underline-offset-4 hover:underline">
                  Start researching
                </Link>
              ) : undefined
            }
          />
        ) : (
          <>
          {/* Phones: one row per session, as on the mobile design board. */}
          <ul className="flex flex-col gap-2.5 md:hidden" aria-label="Sessions">
            {shown.map((s) => {
              const Icon = isScheduled(s)
                ? CalendarClock
                : isSuggested(s)
                  ? Lightbulb
                  : isShared(s)
                    ? Users
                    : Network;
              const tag = isScheduled(s)
                ? "Scheduled"
                : isSuggested(s)
                  ? "Suggested"
                  : isShared(s)
                    ? "Shared"
                    : null;
              return (
                <li key={s.id}>
                  <Link
                    href={ROUTES.session(s.id)}
                    className="flex min-h-11 items-center gap-3 rounded-[14px] border bg-card p-3.5"
                  >
                    <span className="inline-flex size-9 shrink-0 items-center justify-center rounded-[10px] bg-raised" aria-hidden="true">
                      <Icon className="size-[18px] text-orchid" strokeWidth={1.5} />
                    </span>
                    <span className="flex min-w-0 flex-col gap-1">
                      <span className="truncate text-sm font-medium">{s.title}</span>
                      <span className="text-xs text-muted-foreground">{formatRelativeTime(s.updated_at)}</span>
                    </span>
                    {tag ? (
                      <span className="ml-auto shrink-0 rounded-full border border-primary/50 px-2 py-0.5 text-[11px] text-orchid">
                        {tag}
                      </span>
                    ) : (
                      <ChevronRight className="ml-auto size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                    )}
                  </Link>
                </li>
              );
            })}
          </ul>
          <div className="hidden overflow-x-auto rounded-[16px] border border-border bg-card md:block">
            <table className="w-full border-separate border-spacing-0 text-left text-[13px]">
              <thead>
                <tr className="text-xs text-muted-foreground">
                  <th scope="col" className="w-[52%] border-b border-border px-4 py-3 font-medium">Session</th>
                  <th scope="col" className="border-b border-border px-4 py-3 font-medium">Tags</th>
                  <th scope="col" className="border-b border-border px-4 py-3 font-medium">Created</th>
                  <th scope="col" className="border-b border-border px-4 py-3 font-medium">Updated</th>
                  <th scope="col" className="w-12 border-b border-border px-4 py-3 font-medium">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {shown.map((s, i) => {
                  const last = i === shown.length - 1;
                  const cell = cn("px-4 py-3 align-middle", !last && "border-b border-border");
                  return (
                    <tr key={s.id} className="transition-colors hover:bg-raised/40">
                      <td className={cell}>
                        <Link href={ROUTES.session(s.id)} className="font-medium text-foreground hover:text-orchid">
                          {s.title}
                        </Link>
                      </td>
                      <td className={cell}>
                        <Tags session={s} />
                      </td>
                      <td className={cn(cell, "whitespace-nowrap font-mono text-[11px] text-muted-foreground")}>
                        {formatDate(s.created_at, "MMM d, yyyy")}
                      </td>
                      <td className={cn(cell, "whitespace-nowrap font-mono text-[11px] text-muted-foreground")}>
                        {formatRelativeTime(s.updated_at)}
                      </td>
                      <td className={cell}>
                        <ArchiveButton session={s} onArchive={archiveSession} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          </>
        )}
      </section>
    </div>
  );
}
