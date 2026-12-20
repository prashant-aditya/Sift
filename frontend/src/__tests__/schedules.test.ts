import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiFetch }));

import {
  createSchedule,
  deleteSchedule,
  listSchedules,
  resetMockSchedules,
  runScheduleNow,
  updateSchedule,
} from "@/lib/schedules";

const input = {
  query_template: "What's new in {topic}?",
  topics: ["rust"],
  frequency: "daily" as const,
  sources: ["hackernews"],
};

afterEach(() => {
  apiFetch.mockReset();
  vi.unstubAllEnvs();
  resetMockSchedules();
});

describe("schedules client (real backend)", () => {
  it("lists schedules from the backend", async () => {
    apiFetch.mockResolvedValue([{ id: "s1", ...input }]);
    await expect(listSchedules()).resolves.toHaveLength(1);
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/schedules");
  });

  it("treats an unexpected payload as no schedules", async () => {
    apiFetch.mockResolvedValue({ detail: "nope" });
    await expect(listSchedules()).resolves.toEqual([]);
  });

  it("creates, updates, deletes and runs through the API", async () => {
    apiFetch.mockResolvedValue({ id: "s 1" });
    await createSchedule(input);
    await updateSchedule("s 1", { is_active: false });
    await deleteSchedule("s 1");
    await runScheduleNow("s 1");

    expect(apiFetch.mock.calls).toEqual([
      ["/api/v1/schedules", { method: "POST", body: JSON.stringify(input) }],
      ["/api/v1/schedules/s%201", { method: "PATCH", body: '{"is_active":false}' }],
      ["/api/v1/schedules/s%201", { method: "DELETE" }],
      ["/api/v1/schedules/s%201/run", { method: "POST" }],
    ]);
  });

  it("passes backend errors through", async () => {
    apiFetch.mockRejectedValue(new Error("422"));
    await expect(createSchedule(input)).rejects.toThrow("422");
  });
});

describe("schedules client (mock mode)", () => {
  it("keeps schedules in memory and never calls the API", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");

    const created = await createSchedule(input);
    expect(created.is_active).toBe(true);
    expect(created.next_run).toMatch(/T07:00:00/);

    const paused = await updateSchedule(created.id, { is_active: false });
    expect(paused.next_run).toBeNull();
    await expect(listSchedules()).resolves.toHaveLength(1);

    await deleteSchedule(created.id);
    await expect(listSchedules()).resolves.toEqual([]);
    expect(apiFetch).not.toHaveBeenCalled();
  });
});
