import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetchBlob, promiseToast } = vi.hoisted(() => ({
  apiFetchBlob: vi.fn(),
  promiseToast: vi.fn(),
}));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetchBlob: (...args: unknown[]) => apiFetchBlob(...args),
}));
vi.mock("sonner", () => ({ toast: { promise: promiseToast } }));

import { ExportMenu } from "@/components/shared/ExportMenu";
import { ApiError, apiErrorMessage } from "@/lib/api";

type ToastOptions = {
  loading: string;
  success: (filename: string) => string;
  error: (error: unknown) => string;
};

async function choose(item: string) {
  render(<ExportMenu sessionId="s-1" sessionTitle="Kafka: deep dive?" />);
  await userEvent.click(screen.getByRole("button", { name: "Export session" }));
  await userEvent.click(await screen.findByRole("menuitem", { name: item }));
  await waitFor(() => expect(promiseToast).toHaveBeenCalledTimes(1));
  const [promise, options] = promiseToast.mock.calls[0] as [
    Promise<string>,
    ToastOptions,
  ];
  return { promise, options };
}

describe("ExportMenu", () => {
  const click = vi.fn();

  beforeEach(() => {
    // Like sonner, observe the promise so a rejection is handled.
    promiseToast.mockImplementation((promise: Promise<unknown>) => {
      promise.catch(() => {});
    });
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(click);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    apiFetchBlob.mockReset();
    promiseToast.mockReset();
    click.mockReset();
  });

  it("downloads Markdown and reports the file name", async () => {
    apiFetchBlob.mockResolvedValue(new Blob(["# hi"]));

    const { promise, options } = await choose("Export as Markdown");

    await expect(promise).resolves.toBe("Kafka- deep dive-.md");
    expect(apiFetchBlob).toHaveBeenCalledWith(
      "/api/v1/sessions/s-1/export?format=markdown",
      { method: "GET" },
    );
    expect(click).toHaveBeenCalledTimes(1);
    expect(options.loading).toBe("Preparing Markdown export…");
    expect(options.success("Kafka- deep dive-.md")).toBe(
      "Downloaded Kafka- deep dive-.md",
    );
  });

  it("downloads the Obsidian vault", async () => {
    apiFetchBlob.mockResolvedValue(new Blob(["zip"]));
    const { promise } = await choose("Export to Obsidian");
    await expect(promise).resolves.toBe("sift-obsidian-vault.zip");
    expect(apiFetchBlob).toHaveBeenCalledWith(
      "/api/v1/knowledge/export?format=obsidian",
      { method: "GET" },
    );
  });

  it("turns failures into a readable error toast", async () => {
    const failure = new ApiError(404, { detail: "Session not found" });
    apiFetchBlob.mockRejectedValue(failure);

    const { promise, options } = await choose("Export as JSON");

    await expect(promise).rejects.toBe(failure);
    expect(click).not.toHaveBeenCalled();
    expect(options.error(failure)).toBe(
      "JSON export failed: Not found. It may have been deleted.",
    );
  });
});

describe("apiErrorMessage", () => {
  it.each([
    [new ApiError(401, {}), "Sign in to do that."],
    [new ApiError(403, {}), "You don't have access to this."],
    [new ApiError(503, { detail: "Database not configured" }), "Database not configured"],
    [new ApiError(500, { message: "x" }), "Export failed. (HTTP 500)"],
    [new TypeError("Failed to fetch"), "Couldn't reach the Sift server."],
    ["weird", "Export failed."],
  ])("%s", (error, expected) => {
    expect(apiErrorMessage(error, "Export failed.")).toBe(expected);
  });
});
