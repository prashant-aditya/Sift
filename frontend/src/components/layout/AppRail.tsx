"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Bot,
  CalendarClock,
  LayoutDashboard,
  Library,
  Network,
  Plus,
  Search,
  Settings,
  type LucideIcon,
} from "lucide-react";

import { SessionSidebar } from "@/components/layout/SessionSidebar";
import { UserMenu } from "@/components/auth/UserMenu";
import { Wordmark } from "@/components/shared/Wordmark";
import { ROUTES } from "@/lib/constants";
import { cn } from "@/lib/utils";
import type { Session } from "@/types/session";

interface NavItem {
  label: string;
  icon: LucideIcon;
  href: string | null;
  /** Extra paths that count as this item being the current page. */
  match?: (path: string) => boolean;
}

const NAV: NavItem[] = [
  { label: "Research", icon: Search, href: ROUTES.home, match: (p) => p === "/" || p.startsWith("/session/") },
  { label: "Knowledge Graph", icon: Network, href: ROUTES.knowledge },
  { label: "Library", icon: Library, href: ROUTES.library },
  { label: "Dashboard", icon: LayoutDashboard, href: ROUTES.dashboard },
  { label: "Scheduled Research", icon: CalendarClock, href: ROUTES.schedules },
  // Agents ship in a later milestone (M5–M7); shown so the product's
  // direction is visible, but not clickable.
  { label: "AI Agents", icon: Bot, href: null },
];

function isCurrent(item: NavItem, path: string) {
  if (!item.href) return false;
  if (item.match) return item.match(path);
  return path === item.href || path.startsWith(`${item.href}/`);
}

function RailLink({ item, path, onNavigate }: { item: NavItem; path: string; onNavigate?: () => void }) {
  const Icon = item.icon;
  const base = "flex h-9 items-center gap-2.5 rounded-[10px] px-2.5 text-[13px] font-medium transition-colors";
  if (!item.href) {
    return (
      <span aria-disabled="true" className={cn(base, "cursor-default text-muted-foreground/80")}>
        <Icon className="size-4 shrink-0 opacity-70" aria-hidden="true" />
        {item.label}
        <span className="ml-auto rounded-full bg-raised px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
          Soon
        </span>
      </span>
    );
  }
  const current = isCurrent(item, path);
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={current ? "page" : undefined}
      className={cn(
        base,
        current
          ? "bg-card text-foreground shadow-[inset_0_0_0_1px_var(--border)]"
          : "text-muted-foreground hover:bg-card/60 hover:text-foreground",
      )}
    >
      <Icon className={cn("size-4 shrink-0", current ? "text-orchid" : "")} aria-hidden="true" />
      {item.label}
    </Link>
  );
}

interface AppRailProps {
  sessions: Session[];
  isLoading: boolean;
  onArchive: (id: string) => void;
  /** Called after a link is followed (closes the mobile drawer). */
  onNavigate?: () => void;
  /** Rendered next to the wordmark, e.g. the collapse button. */
  headerSlot?: React.ReactNode;
}

/** The signed-in app rail: navigation, recent sessions, settings, account. */
export function AppRail({ sessions, isLoading, onArchive, onNavigate, headerSlot }: AppRailProps) {
  const path = usePathname() ?? "/";

  return (
    <div className="flex h-full min-h-0 flex-col gap-1 px-3.5 pb-3 pt-5">
      <div className="flex items-center justify-between px-2 pb-3.5">
        <Link href={ROUTES.home} onClick={onNavigate} aria-label="Sift home" className="rounded-md">
          <Wordmark size={24} />
        </Link>
        {headerSlot}
      </div>

      <Link
        href={ROUTES.home}
        onClick={onNavigate}
        className="mb-3 flex h-[38px] items-center justify-center gap-2 rounded-full bg-primary text-[13px] font-medium text-primary-foreground transition-colors hover:bg-primary/90"
      >
        <Plus className="size-4" aria-hidden="true" />
        New research
      </Link>

      <nav aria-label="Main" className="flex flex-col gap-1">
        {NAV.map((item) => (
          <RailLink key={item.label} item={item} path={path} onNavigate={onNavigate} />
        ))}
      </nav>

      <p className="meta-label px-2.5 pb-1 pt-4 !text-[10px]">Recent</p>
      <SessionSidebar
        sessions={sessions}
        isLoading={isLoading}
        onArchive={onArchive}
        onNavigate={onNavigate}
        className="min-h-0 flex-1"
      />

      <div className="flex flex-col gap-1 pt-2">
        <RailLink item={{ label: "Settings", icon: Settings, href: ROUTES.settings, match: (p) => p === "/settings" }} path={path} onNavigate={onNavigate} />
        <div className="mt-1 border-t border-border pt-3">
          <UserMenu variant="rail" />
        </div>
      </div>
    </div>
  );
}
