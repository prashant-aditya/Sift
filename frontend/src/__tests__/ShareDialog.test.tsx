import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch, toast } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock("@/lib/api", () => ({
  apiFetch,
  apiErrorMessage: (_e: unknown, fallback = "Something went wrong.") => fallback,
}));
vi.mock("sonner", () => ({ toast }));

import { ShareDialog } from "@/components/shared/ShareDialog";

const ada = { id: "u-ada", email: "ada@example.com", role: "editor" as const };

function routeApi(overrides: Record<string, unknown> = {}) {
  apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${path}`;
    if (key in overrides) {
      const value = overrides[key];
      if (value instanceof Error) throw value;
      return value;
    }
    if (key.endsWith("/collaborators")) return { collaborators: [ada] };
    if (key.startsWith("POST") && key.endsWith("/share")) {
      return {
        url: "http://localhost:3000/session/s1?share=tok",
        token: "tok",
        collaborators: [ada],
      };
    }
    return undefined;
  });
}

async function openDialog() {
  const user = userEvent.setup();
  render(<ShareDialog sessionId="s1" sessionTitle="Raft vs Paxos" />);
  await user.click(screen.getByRole("button", { name: "Share session" }));
  return user;
}

afterEach(() => {
  apiFetch.mockReset();
  toast.success.mockReset();
  toast.error.mockReset();
});

describe("ShareDialog", () => {
  it("lists the people who already have access", async () => {
    routeApi();
    await openDialog();
    const list = await screen.findByRole("list", { name: "People with access" });
    expect(within(list).getByText("ada@example.com")).toBeInTheDocument();
    expect(within(list).getByText("editor")).toBeInTheDocument();
  });

  it("generates a link and confirms the copy with a toast", async () => {
    routeApi();
    const user = await openDialog();
    const writeText = vi.spyOn(navigator.clipboard, "writeText").mockResolvedValue();

    await user.click(screen.getByRole("button", { name: /Generate Link/ }));
    const field = screen.getByRole("textbox", { name: "Share link" });
    await waitFor(() =>
      expect(field).toHaveValue("http://localhost:3000/session/s1?share=tok"),
    );
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/sessions/s1/share", {
      method: "POST",
      body: JSON.stringify({ role: "viewer" }),
    });

    await user.click(screen.getByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith("http://localhost:3000/session/s1?share=tok");
    expect(toast.success).toHaveBeenCalledWith("Link copied", expect.anything());
  });

  it("removes a collaborator", async () => {
    routeApi();
    const user = await openDialog();
    await user.click(await screen.findByRole("button", { name: "Remove ada@example.com" }));

    expect(apiFetch).toHaveBeenCalledWith("/api/v1/sessions/s1/collaborators/u-ada", {
      method: "DELETE",
    });
    await waitFor(() =>
      expect(screen.queryByRole("list", { name: "People with access" })).not.toBeInTheDocument(),
    );
  });

  it("turns off share links", async () => {
    routeApi();
    const user = await openDialog();
    await user.click(screen.getByRole("button", { name: /Turn off links/ }));
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/sessions/s1/share", { method: "DELETE" });
    expect(toast.success).toHaveBeenCalledWith("Share links turned off", expect.anything());
  });

  it("shows the reason when a link can't be created", async () => {
    routeApi({ "POST /api/v1/sessions/s1/share": new Error("403") });
    const user = await openDialog();
    await user.click(screen.getByRole("button", { name: /Generate Link/ }));
    expect(await screen.findByText("Couldn't create a share link.")).toBeInTheDocument();
  });
});
