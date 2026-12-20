"use client";

import dynamic from "next/dynamic";
import { ROUTES } from "@/lib/constants";
import Link from "next/link";

const KnowledgeGraph = dynamic(
  () =>
    import("@/components/knowledge/KnowledgeGraph").then((m) => m.KnowledgeGraph),
  {
    ssr: false,
    loading: () => (
      <div className="rounded-[20px] border border-border bg-card p-6">
        <p className="text-sm text-muted-foreground">Loading graph…</p>
      </div>
    ),
  },
);

export default function KnowledgePage() {
  return (
    <div className="mx-auto w-full max-w-[1280px] space-y-6 px-5 py-8 sm:px-8">
      <div className="flex flex-wrap items-end gap-4">
        <div className="min-w-0 flex-1">
          <h1 className="font-serif text-[clamp(32px,4vw,44px)] font-normal leading-tight">Knowledge graph</h1>
          <p className="mt-2 text-sm text-muted-foreground">
            The concepts, technologies and people your research mentions, and how they connect. Pick one to see the sessions behind it.
          </p>
        </div>
        <Link
          href={ROUTES.home}
          className="inline-flex h-9 items-center rounded-full bg-primary px-4 text-[13px] font-medium text-primary-foreground hover:bg-primary/90"
        >
          New research
        </Link>
      </div>

      <KnowledgeGraph />
    </div>
  );
}
