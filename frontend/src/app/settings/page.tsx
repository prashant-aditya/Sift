"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTheme } from "next-themes";
import { useRef, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode } from "react";
import { ArrowRight, FileDown, LogIn, LogOut, Monitor, Moon, Sun, type LucideIcon } from "lucide-react";
import { toast } from "sonner";

import { ROUTES } from "@/lib/constants";
import { apiErrorMessage } from "@/lib/api";
import { exportKnowledge } from "@/lib/download";
import { saveResearchDefaults, useResearchDefaults } from "@/lib/preferences";
import { useAuth } from "@/hooks/useAuth";
import { useSources } from "@/hooks/useSources";
import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/shared/Segmented";
import { SourceChip } from "@/components/shared/SourceChip";
import { cn } from "@/lib/utils";
import type { ResearchDepth } from "@/types/research";

const emptySubscribe = () => () => {};

function useIsClient() {
  return useSyncExternalStore(
    emptySubscribe,
    () => true,
    () => false,
  );
}

const THEMES: { value: string; label: string; icon: LucideIcon }[] = [
  { value: "dark", label: "Dark", icon: Moon },
  { value: "light", label: "Light", icon: Sun },
  { value: "system", label: "System", icon: Monitor },
];

const DEPTHS: { value: ResearchDepth; label: string; hint: string }[] = [
  { value: "quick", label: "Quick", hint: "A fast answer from fewer sources" },
  { value: "standard", label: "Standard", hint: "Balanced depth and speed" },
  { value: "deep", label: "Deep", hint: "An agent plans, searches and checks its work" },
];

function SettingsSection({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      aria-labelledby={id}
      className="flex flex-wrap gap-x-8 gap-y-[18px] rounded-card border bg-card px-6 py-[22px]"
    >
      <div className="flex-[1_1_220px]">
        <h2 id={id} className="text-[15px] font-semibold">
          {title}
        </h2>
        <p className="mt-1.5 text-[13px] leading-normal text-muted-foreground">{description}</p>
      </div>
      <div className="flex min-w-0 flex-[2_1_360px] flex-col gap-3.5">{children}</div>
    </section>
  );
}

function ThemePicker() {
  const { theme, setTheme } = useTheme();
  const isClient = useIsClient();
  const current = isClient ? (theme ?? "dark") : "dark";
  const refs = useRef<(HTMLButtonElement | null)[]>([]);

  const onKeyDown = (e: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (index + step + THEMES.length) % THEMES.length;
    setTheme(THEMES[next].value);
    refs.current[next]?.focus();
  };

  return (
    <div role="radiogroup" aria-label="Theme" className="flex flex-wrap gap-2.5">
      {THEMES.map((t, i) => {
        const on = current === t.value;
        const Icon = t.icon;
        return (
          <button
            key={t.value}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={on}
            tabIndex={on ? 0 : -1}
            disabled={!isClient}
            onClick={() => setTheme(t.value)}
            onKeyDown={(e) => onKeyDown(e, i)}
            className={cn(
              "flex flex-[1_1_110px] flex-col items-start gap-2.5 rounded-[14px] border p-3.5 text-left transition-colors",
              on ? "border-primary/65 bg-primary/[0.08]" : "bg-surface-2 hover:border-foreground/25",
            )}
          >
            <Icon className={cn("size-[18px]", on ? "text-orchid" : "text-muted-foreground")} aria-hidden="true" />
            <span className="text-[13px] font-medium">{t.label}</span>
          </button>
        );
      })}
    </div>
  );
}

function ResearchDefaultsEditor() {
  const defaults = useResearchDefaults();
  const { sources } = useSources();
  const [saved, setSaved] = useState(false);
  const deselected = new Set(defaults.deselected);
  const available = sources.filter((s) => s.available !== false);
  const unavailable = sources.filter((s) => s.available === false);

  const save = (next: { depth?: ResearchDepth; deselected?: string[] }) => {
    saveResearchDefaults({ ...defaults, ...next });
    setSaved(true);
  };

  const toggle = (name: string) => {
    const next = new Set(deselected);
    if (next.has(name)) {
      next.delete(name);
    } else {
      // Keep at least one source on.
      if (available.filter((s) => !next.has(s.name)).length <= 1) {
        toast.info("Keep at least one source on");
        return;
      }
      next.add(name);
    }
    save({ deselected: [...next] });
  };

  return (
    <>
      <div className="flex flex-col gap-2">
        <span className="text-[13px] font-medium">Depth</span>
        <Segmented
          label="Default depth"
          value={defaults.depth}
          options={DEPTHS}
          onChange={(depth) => save({ depth })}
        />
      </div>
      <div className="flex flex-col gap-2">
        <span className="text-[13px] font-medium">Sources</span>
        <div role="group" aria-label="Default sources" className="flex flex-wrap gap-2">
          {sources.map((s) => (
            <SourceChip
              key={s.name}
              source={s}
              role="checkbox"
              size="sm"
              checked={!deselected.has(s.name)}
              onToggle={() => toggle(s.name)}
            />
          ))}
        </div>
        {unavailable.length > 0 && (
          <p className="text-xs text-muted-foreground">
            {unavailable
              .map((s) => `${s.displayName}: ${s.unavailableReason || "not available on this server"}`)
              .join(" · ")}
          </p>
        )}
      </div>
      <p role="status" className="min-h-4 text-xs text-success">
        {saved ? "Saved in this browser." : ""}
      </p>
    </>
  );
}

function ExportButtons() {
  const run = (label: string, format: "obsidian" | "json") =>
    toast.promise(exportKnowledge(format), {
      loading: `Preparing ${label}…`,
      success: (filename) => `Downloaded ${filename}`,
      error: (error: unknown) => `${label} failed: ${apiErrorMessage(error, "Export failed.")}`,
    });
  return (
    <>
      <div className="flex flex-wrap gap-2.5">
        <Button variant="outline" size="sm" onClick={() => run("Obsidian vault", "obsidian")}>
          <FileDown aria-hidden="true" />
          Export knowledge as Obsidian vault
        </Button>
        <Button variant="outline" size="sm" onClick={() => run("JSON export", "json")}>
          <FileDown aria-hidden="true" />
          Export as JSON
        </Button>
      </div>
      <Link
        href={ROUTES.schedules}
        className="inline-flex items-center gap-1.5 self-start rounded-sm text-[13px] text-orchid underline-offset-4 hover:underline"
      >
        Manage scheduled research
        <ArrowRight className="size-3.5" aria-hidden="true" />
      </Link>
    </>
  );
}

function Account() {
  const router = useRouter();
  const { user, signOut } = useAuth();

  if (!user) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <p className="text-sm text-muted-foreground">You&apos;re not signed in.</p>
        <Button
          variant="outline"
          size="sm"
          className="ml-auto"
          nativeButton={false}
          render={<Link href={ROUTES.login} />}
        >
          <LogIn aria-hidden="true" />
          Sign in
        </Button>
      </div>
    );
  }

  const email = user.email ?? "";
  const name =
    (user.user_metadata?.full_name as string | undefined) ??
    (user.user_metadata?.name as string | undefined) ??
    "Your account";

  return (
    <div className="flex flex-wrap items-center gap-3">
      <span
        aria-hidden="true"
        className="inline-flex size-9 items-center justify-center rounded-full bg-gradient-to-br from-[#3b2a66] to-raised text-[13px] font-semibold text-orchid"
      >
        {(name === "Your account" ? email : name).slice(0, 1).toUpperCase()}
      </span>
      <span className="flex min-w-0 flex-col">
        <span className="text-sm">{name}</span>
        <span className="truncate font-mono text-xs text-muted-foreground">{email}</span>
      </span>
      <Button
        variant="outline"
        size="sm"
        className="ml-auto"
        onClick={async () => {
          await signOut();
          router.push("/");
          router.refresh();
        }}
      >
        <LogOut aria-hidden="true" />
        Sign out
      </Button>
    </div>
  );
}

export default function SettingsPage() {
  return (
    <div className="mx-auto w-full max-w-[1060px] px-5 pt-7 pb-8 md:px-8 lg:px-10">
      <div className="flex max-w-[980px] flex-col gap-4">
        <div>
          <h1 className="font-serif text-[36px] leading-[1.1] font-normal tracking-[-0.01em]">Settings</h1>
          <p className="mt-1.5 text-sm text-muted-foreground">Saved in this browser unless noted.</p>
        </div>
        <SettingsSection id="appearance" title="Appearance" description="Dark is the default. System follows your device.">
          <ThemePicker />
        </SettingsSection>
        <SettingsSection
          id="research-defaults"
          title="Research defaults"
          description="Used for every new research. You can change both before each run."
        >
          <ResearchDefaultsEditor />
        </SettingsSection>
        <SettingsSection
          id="data-export"
          title="Data and export"
          description="Everything is stored on your own server. Take a full copy any time."
        >
          <ExportButtons />
        </SettingsSection>
        <SettingsSection
          id="account"
          title="Account"
          description="Sessions you save are private unless you share them."
        >
          <Account />
        </SettingsSection>
      </div>
    </div>
  );
}
