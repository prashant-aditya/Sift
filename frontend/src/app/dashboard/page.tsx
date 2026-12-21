"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { BarChart3, ChartColumn, RotateCcw } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/shared/EmptyState";
import { isEmptyAnalytics, type AnalyticsResponse } from "@/lib/analytics";
import { ROUTES } from "@/lib/constants";
import { SourcePerformance } from "@/components/dashboard/SourcePerformance";
import { CacheStats } from "@/components/dashboard/CacheStats";
import { KnowledgeStats } from "@/components/dashboard/KnowledgeStats";
import { RecentSessions } from "@/components/dashboard/RecentSessions";
import { SuggestionCards } from "@/components/dashboard/SuggestionCards";
import { DashboardCard, StatTile } from "@/components/dashboard/StatTile";
import { activityPeak, percentChange } from "@/components/dashboard/format";
import { useAnalytics } from "@/hooks/useAnalytics";

// Recharts loads only on this page, and only in the browser.
const ActivityChart = dynamic(
  () => import("@/components/dashboard/ActivityChart").then((m) => m.ActivityChart),
  { ssr: false, loading: () => <Skeleton className="h-56 w-full" /> },
);
const TopEntities = dynamic(
  () => import("@/components/dashboard/TopEntities").then((m) => m.TopEntities),
  { ssr: false, loading: () => <Skeleton className="h-64 w-full" /> },
);

const linkClass = "rounded-sm text-orchid underline-offset-4 hover:underline";

function DashboardHeading() {
  return (
    <div className="mb-1.5">
      <h1 className="font-serif text-[36px] leading-[1.1] font-normal tracking-[-0.01em]">Dashboard</h1>
      <p className="mt-1.5 text-sm text-muted-foreground">
        Your research at a glance. Every number is measured from your own sessions.
      </p>
    </div>
  );
}

function Shell({ children, busy }: { children: React.ReactNode; busy?: boolean }) {
  return (
    <div
      className="mx-auto flex w-full max-w-[1200px] flex-col gap-4 px-5 pt-7 pb-8 md:px-8 lg:px-10"
      aria-busy={busy || undefined}
    >
      <DashboardHeading />
      {children}
    </div>
  );
}

/** Researches in the last four weeks compared with the four before. */
function recentResearches(weeks: AnalyticsResponse["research_by_week"]) {
  const last = weeks.slice(-4).reduce((s, w) => s + w.queries, 0);
  const prev = weeks.slice(-8, -4).reduce((s, w) => s + w.queries, 0);
  return { last, change: weeks.length >= 8 ? percentChange(prev, last) : null };
}

export default function DashboardPage() {
  const { status, data, error, reload } = useAnalytics();

  if (status === "loading" || status === "idle") {
    return (
      <Shell busy>
        <div className="grid grid-cols-2 gap-3 sm:gap-3.5 xl:grid-cols-4">
          {Array.from({ length: 4 }, (_, i) => (
            <Skeleton key={i} className="h-[118px] rounded-card" />
          ))}
        </div>
        <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
          <Skeleton className="h-[300px] rounded-card lg:col-span-7" />
          <Skeleton className="h-[300px] rounded-card lg:col-span-5" />
        </div>
      </Shell>
    );
  }

  if (status === "error") {
    return (
      <Shell>
        <EmptyState
          icon={BarChart3}
          title="Couldn't load analytics"
          description={error ?? "Failed to load analytics."}
          action={
            <Button variant="outline" onClick={() => void reload()}>
              <RotateCcw aria-hidden="true" />
              Retry
            </Button>
          }
        />
      </Shell>
    );
  }

  if (status !== "success" || !data) return null;

  if (isEmptyAnalytics(data)) {
    return (
      <Shell>
        <EmptyState
          icon={BarChart3}
          title="No research yet"
          description="Your charts fill in as you research: activity, source speed, cache hits and the entities you meet most."
          action={
            <Link href={ROUTES.home} className={buttonVariants()}>
              Start researching
            </Link>
          }
        />
      </Shell>
    );
  }

  const researches = recentResearches(data.research_by_week);
  const peak = activityPeak(data.research_by_week);

  return (
    <Shell>
      <div className="grid grid-cols-2 gap-3 sm:gap-3.5 xl:grid-cols-4">
        <StatTile
          label="Researches"
          value={(data.total_queries ?? 0).toLocaleString()}
          icon={ChartColumn}
          delta={researches.change}
          sub={`${researches.last} in the last 4 weeks`}
        />
        <KnowledgeStats
          totalSessions={data.total_sessions}
          graph={data.knowledge_graph_stats}
          byWeek={data.knowledge_by_week}
        />
        <CacheStats data={data.cache_stats} />
      </div>

      <SuggestionCards />

      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
        <DashboardCard
          title="Research activity"
          meta="Researches per week"
          action={peak && <span className="text-muted-foreground">{peak}</span>}
          className="lg:col-span-6 xl:col-span-7"
        >
          <ActivityChart data={data.research_by_week} />
        </DashboardCard>
        <DashboardCard title="Source health" meta="Success · average time" className="lg:col-span-6 xl:col-span-5">
          <SourcePerformance data={data.source_performance} />
        </DashboardCard>
      </div>

      <div className="grid grid-cols-1 gap-3.5 lg:grid-cols-12">
        <DashboardCard
          title="Recent sessions"
          action={
            <Link href={ROUTES.library} className={linkClass}>
              Open library
            </Link>
          }
          className="lg:col-span-7"
        >
          <RecentSessions />
        </DashboardCard>
        <DashboardCard
          title="Top entities"
          meta="By mentions"
          action={
            <Link href={ROUTES.knowledge} className={linkClass}>
              Open graph
            </Link>
          }
          className="lg:col-span-5"
        >
          <TopEntities data={data.top_entities} />
        </DashboardCard>
      </div>
    </Shell>
  );
}
