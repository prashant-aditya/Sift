"use client";

import { useMemo } from "react";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Bell,
  Lightbulb,
  RefreshCw,
  AlertTriangle,
  Check,
  CheckCheck,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useNotifications } from "@/hooks/useNotifications";
import { ROUTES } from "@/lib/constants";
import { SUGGESTIONS_ANCHOR, suggestionHref } from "@/lib/suggestions";
import { cn } from "@/lib/utils";
import type { Notification } from "@/types/notification";

function iconForType(type: Notification["type"]) {
  const t = (type ?? "").toString().toLowerCase();
  if (t === "proactive_research") return Lightbulb;
  if (t === "knowledge_update") return RefreshCw;
  if (t === "contradiction_found") return AlertTriangle;
  return Bell;
}

function formatTimestamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, {
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** A new suggestion: "Research now" runs it straight away. */
function suggestionLink(n: Notification): string | null {
  if (!n.suggestion_id || !n.suggestion_query) return null;
  return suggestionHref({ id: n.suggestion_id, suggested_query: n.suggestion_query });
}

export function getNotificationHref(n: Notification): string {
  const suggestion = suggestionLink(n);
  if (suggestion) return suggestion;
  if (n.session_id) return ROUTES.session(encodeURIComponent(n.session_id));
  // Several new suggestions: the list on the dashboard.
  if (n.type === "proactive_research") return `${ROUTES.dashboard}#${SUGGESTIONS_ANCHOR}`;
  return ROUTES.dashboard;
}

export function NotificationBell() {
  const router = useRouter();
  const { notifications, unreadCount, markAsRead, markAllAsRead, refresh, isLoading } =
    useNotifications();

  const recent = useMemo(() => notifications.slice(0, 10), [notifications]);

  async function onNotificationClick(n: Notification) {
    if (!n.is_read) await markAsRead(n.id);
    router.push(getNotificationHref(n));
  }

  return (
    <DropdownMenu
      onOpenChange={(open) => {
        if (open) void refresh();
      }}
    >
      <DropdownMenuTrigger
        render={
          <Button
            variant="ghost"
            size="icon"
            className="touch-target relative"
            aria-label={
              unreadCount > 0
                ? `Notifications (${unreadCount} unread)`
                : "Notifications"
            }
            aria-busy={isLoading ? "true" : undefined}
          />
        }
      >
        <Bell className="h-5 w-5" />
        {unreadCount > 0 && (
          <span
            className="absolute -right-0.5 -top-0.5 inline-flex min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] font-semibold leading-4 text-destructive-foreground"
            aria-hidden="true"
          >
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </DropdownMenuTrigger>

      <DropdownMenuContent
        align="end"
        side="bottom"
        sideOffset={8}
        className="w-[min(22rem,calc(100vw-2rem))]"
      >
        {/* Base UI requires group labels to sit inside a group. */}
        <DropdownMenuGroup>
          <DropdownMenuLabel>Notifications</DropdownMenuLabel>
        </DropdownMenuGroup>
        <DropdownMenuSeparator />
        {unreadCount > 0 && (
          <>
            <DropdownMenuItem onClick={() => void markAllAsRead()}>
              <CheckCheck className="size-4" />
              Mark all as read
            </DropdownMenuItem>
            <DropdownMenuSeparator />
          </>
        )}

        {recent.length === 0 ? (
          <div className="px-2 py-2 text-sm text-muted-foreground">
            You’re all caught up.
          </div>
        ) : (
          recent.map((n) => {
            const Icon = iconForType(n.type);
            const ts = formatTimestamp(n.created_at);
            const runsSuggestion = suggestionLink(n) !== null;
            return (
              <DropdownMenuItem
                key={n.id}
                onClick={() => onNotificationClick(n)}
                className="flex items-start gap-2"
              >
                <div className="mt-0.5 flex size-5 items-center justify-center">
                  <Icon
                    className={cn(
                      "size-4",
                      n.type === "proactive_research" && "text-orchid",
                    )}
                    aria-hidden="true"
                  />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate font-medium">{n.title}</span>
                    {!n.is_read && (
                      <span className="ml-auto inline-flex items-center gap-1 text-xs text-muted-foreground">
                        <span className="size-1.5 rounded-full bg-destructive" />
                        Unread
                      </span>
                    )}
                    {n.is_read && (
                      <span className="ml-auto inline-flex items-center gap-1 text-xs text-muted-foreground">
                        <Check className="size-3.5" />
                        Read
                      </span>
                    )}
                  </div>
                  <div className="line-clamp-2 text-xs text-muted-foreground">
                    {n.body}
                  </div>
                  {runsSuggestion && (
                    <div className="mt-1 inline-flex items-center gap-1 text-xs font-medium text-orchid">
                      Research now
                      <ArrowRight className="size-3" aria-hidden="true" />
                    </div>
                  )}
                  {ts && (
                    <div className="mt-1 text-[11px] text-muted-foreground/80">
                      {ts}
                    </div>
                  )}
                </div>
              </DropdownMenuItem>
            );
          })
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

