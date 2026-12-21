"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import { Skeleton } from "@/components/ui/skeleton";
import { useSession } from "@/hooks/useSession";
import { formatRelativeTime } from "@/lib/utils";
import type { Session } from "@/types/session";

function detail(session: Session): string {
  const parts = [formatRelativeTime(session.updated_at)];
  if (session.tags?.includes("scheduled")) parts.push("scheduled");
  if (session.tags?.includes("proactive")) parts.push("suggested");
  if ((session.role ?? "owner") !== "owner") parts.push("shared with you");
  return parts.join(" · ");
}

/** The five most recently updated sessions, each linking to its page. */
export function RecentSessions() {
  const { sessions, isLoading, error } = useSession();
  const recent = [...sessions]
    .sort((a, b) => +new Date(b.updated_at) - +new Date(a.updated_at))
    .slice(0, 5);

  if (isLoading) {
    return (
      <div className="space-y-3" aria-busy="true">
        {Array.from({ length: 4 }, (_, i) => (
          <Skeleton key={i} className="h-5 w-full" />
        ))}
      </div>
    );
  }
  if (error) return <p className="text-sm text-muted-foreground">{error}</p>;
  if (!recent.length) return <p className="text-sm text-muted-foreground">No saved sessions yet.</p>;

  return (
    <ul className="divide-y">
      {recent.map((s) => (
        <li key={s.id}>
          <Link
            href={`/session/${s.id}`}
            className="group flex items-center gap-3 rounded-sm py-[11px] text-[13px]"
          >
            <span className="min-w-0 flex-1 truncate group-hover:text-orchid">{s.title}</span>
            <span className="shrink-0 text-xs whitespace-nowrap text-muted-foreground">{detail(s)}</span>
            <ChevronRight className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
          </Link>
        </li>
      ))}
    </ul>
  );
}
