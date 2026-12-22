"use client";

import Link from "next/link";
import { ThemeToggle } from "@/components/shared/ThemeToggle";
import { NotificationBell } from "@/components/shared/NotificationBell";
import { Wordmark } from "@/components/shared/Wordmark";
import { useAuth } from "@/hooks/useAuth";
import { API_BASE_URL } from "@/lib/api";
import { ROUTES } from "@/lib/constants";

interface HeaderProps {
  /** Signed in with the app rail showing: a slim top bar. */
  signedIn?: boolean;
  mobileNavSlot?: React.ReactNode;
  sidebarToggleSlot?: React.ReactNode;
}

const MARKETING_LINKS = [
  { label: "How it works", href: "/#how-it-works" },
  { label: "AI agents", href: ROUTES.agents },
  { label: "Sources", href: "/#sources" },
  { label: "Self-hosting", href: "/#self-hosting" },
];

export function Header({ signedIn = false, mobileNavSlot, sidebarToggleSlot }: HeaderProps) {
  const { isLoading: authLoading } = useAuth();

  if (signedIn) {
    // Signed in: navigation lives in the rail; the bar holds global actions.
    return (
      <header
        className="relative z-10 flex h-14 shrink-0 items-center gap-2 border-b border-border bg-background/70 px-4 text-foreground"
        role="banner"
      >
        {sidebarToggleSlot}
        {mobileNavSlot}
        <Link href={ROUTES.home} aria-label="Sift home" className="rounded-md lg:hidden">
          <Wordmark size={20} />
        </Link>
        <div className="ml-auto flex items-center gap-1">
          <NotificationBell />
          <ThemeToggle />
        </div>
      </header>
    );
  }

  // Signed out: the product's top navigation.
  return (
    <header
      className="relative z-10 flex h-16 shrink-0 items-center gap-6 border-b border-border/60 bg-deep/60 px-4 text-foreground sm:px-6"
      role="banner"
    >
      <Link href={ROUTES.home} aria-label="Sift home" className="rounded-md">
        <Wordmark size={24} />
      </Link>
      <nav aria-label="Product" className="hidden items-center gap-6 md:flex">
        {MARKETING_LINKS.map((l) => (
          <Link key={l.label} href={l.href} className="text-[13px] text-muted-foreground transition-colors hover:text-foreground">
            {l.label}
          </Link>
        ))}
        <a
          href={`${API_BASE_URL}/docs`}
          target="_blank"
          rel="noopener noreferrer"
          className="text-[13px] text-muted-foreground transition-colors hover:text-foreground"
        >
          API
        </a>
      </nav>
      <div className="ml-auto flex items-center gap-2">
        <ThemeToggle />
        {!authLoading && (
          <>
            <Link
              href={ROUTES.login}
              className="inline-flex h-9 items-center rounded-full px-3 text-[13px] font-medium text-foreground transition-colors hover:bg-card"
            >
              Sign in
            </Link>
            <Link
              href={ROUTES.signup}
              className="hidden h-9 items-center rounded-full bg-primary px-4 text-[13px] font-medium text-primary-foreground transition-colors hover:bg-primary/90 sm:inline-flex"
            >
              Get started
            </Link>
          </>
        )}
      </div>
    </header>
  );
}
