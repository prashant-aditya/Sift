/**
 * Regression: Base UI throws "MenuGroupRootContext is missing" when a
 * DropdownMenuLabel is not inside a DropdownMenuGroup, which crashed these
 * menus as soon as they opened.
 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
}));
vi.mock("@/hooks/useAuth", () => ({
  useAuth: () => ({
    user: {
      email: "reader@example.com",
      user_metadata: { full_name: "Ada Reader" },
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("@/hooks/useNotifications", () => ({
  useNotifications: () => ({
    notifications: [
      {
        id: "n1",
        type: "knowledge_update",
        title: "New findings",
        body: "Your schedule found 3 new sources.",
        is_read: false,
        created_at: "2026-12-01T10:00:00Z",
      },
    ],
    unreadCount: 1,
    markAsRead: vi.fn(),
    markAllAsRead: vi.fn(),
    refresh: vi.fn(async () => {}),
    isLoading: false,
  }),
}));

import { UserMenu } from "@/components/auth/UserMenu";
import { NotificationBell } from "@/components/shared/NotificationBell";

describe("dropdown menus open without crashing", () => {
  it("user menu shows the account and actions", async () => {
    render(<UserMenu />);
    await userEvent.click(screen.getByRole("button", { name: "User menu" }));
    expect(await screen.findByText("Ada Reader")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Log out" })).toBeInTheDocument();
  });

  it("notification bell lists notifications under its label", async () => {
    render(<NotificationBell />);
    await userEvent.click(screen.getByRole("button", { name: /notifications/i }));
    expect(await screen.findByText("Notifications")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /New findings/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /Mark all as read/ })).toBeInTheDocument();
  });
});
