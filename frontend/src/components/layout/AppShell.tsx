"use client";

import { useState, useCallback } from "react";
import { usePathname } from "next/navigation";
import { PanelLeftClose, PanelLeft } from "lucide-react";

import { CosmicBackground } from "@/components/cosmic/CosmicBackground";
import { Button } from "@/components/ui/button";
import { AppRail } from "@/components/layout/AppRail";
import { Header } from "@/components/layout/Header";
import { MobileNav } from "@/components/layout/MobileNav";
import { useSession } from "@/hooks/useSession";
import { useAuth } from "@/hooks/useAuth";
import { useSkyScene } from "@/lib/sky-scene";
import { cn } from "@/lib/utils";

/** Design spec: a 220–260 px left rail. */
const SIDEBAR_WIDTH = 240;

interface AppShellProps {
  children: React.ReactNode;
}

export function AppShell({ children }: AppShellProps) {
  const [collapsed, setCollapsed] = useState(false);
  const { sessions, isLoading, archiveSession } = useSession();
  const { isAuthenticated, isLoading: authLoading } = useAuth();

  const pathname = usePathname();
  // Sign in and sign up have their own full-page layout.
  const bare = pathname?.startsWith("/auth/") ?? false;

  // The full sky on the landing and sign-in pages, a quiet one where people work.
  const scene = useSkyScene(bare || pathname === "/" ? "full" : "quiet");

  const toggleCollapsed = useCallback(() => setCollapsed((c) => !c), []);

  // Fade pages in after a client-side page change, never on the first load
  // (that would delay the first paint). Off when reduced motion is preferred.
  const [firstPath] = useState(pathname);
  const [navigated, setNavigated] = useState(false);
  if (!navigated && pathname !== firstPath) setNavigated(true);

  const showSidebar = isAuthenticated && !authLoading && !bare;

  const sidebarToggle = showSidebar && collapsed ? (
    <Button
      variant="ghost"
      size="icon-sm"
      onClick={toggleCollapsed}
      className="hidden lg:inline-flex"
      aria-label="Expand sidebar"
    >
      <PanelLeft className="size-4" />
    </Button>
  ) : null;

  const mobileNav = showSidebar ? (
    <MobileNav
      sessions={sessions}
      isLoading={isLoading}
      onArchive={archiveSession}
    />
  ) : null;

  return (
    <div className="relative isolate flex h-dvh overflow-hidden bg-background">
      <CosmicBackground scene={scene} />
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:rounded-md focus:bg-popover focus:px-3 focus:py-2 focus:text-sm focus:text-popover-foreground focus:shadow-md focus:outline-none focus:ring-2 focus:ring-ring"
      >
        Skip to main content
      </a>
      {showSidebar && (
        <aside
          className={cn(
            "relative z-10 hidden lg:flex flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground",
            "transition-[width] duration-200 ease-in-out motion-reduce:transition-none",
            collapsed && "border-r-0",
          )}
          style={{ width: collapsed ? 0 : SIDEBAR_WIDTH }}
          aria-label="Session sidebar"
          // Collapsed: keep its links out of the tab order and screen readers.
          inert={collapsed}
        >
          <div className="h-full overflow-hidden" style={{ width: SIDEBAR_WIDTH }}>
            <AppRail
              sessions={sessions}
              isLoading={isLoading}
              onArchive={archiveSession}
              headerSlot={
                <Button
                  variant="ghost"
                  size="icon-sm"
                  onClick={toggleCollapsed}
                  aria-label="Collapse sidebar"
                  className="text-muted-foreground"
                >
                  <PanelLeftClose className="size-4" />
                </Button>
              }
            />
          </div>
        </aside>
      )}

      <div className="relative z-[1] flex min-w-0 flex-1 flex-col overflow-hidden">
        {!bare && (
          <Header
            signedIn={showSidebar}
            sidebarToggleSlot={sidebarToggle}
            mobileNavSlot={mobileNav}
          />
        )}
        {/* tabIndex -1: the skip link moves focus here (screen readers start reading from it). */}
        <main
          // A new key per page restarts the fade (each route mounts its own page anyway).
          key={navigated ? pathname : undefined}
          id="main"
          tabIndex={-1}
          className={cn(
            "flex-1 overflow-y-auto outline-none",
            navigated && "motion-safe:animate-in motion-safe:fade-in motion-safe:duration-200",
          )}
        >
          {children}
        </main>
      </div>
    </div>
  );
}
