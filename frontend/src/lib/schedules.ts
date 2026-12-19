import { z } from "zod";
import { apiFetch } from "@/lib/api";
import { shouldUseMock } from "@/lib/mock-sse";

export const scheduleFrequencySchema = z.enum(["daily", "weekly"]);

export const scheduleInputSchema = z.object({
  query_template: z
    .string()
    .trim()
    .min(1, "Query template is required"),
  topics: z
    .array(z.string().trim().min(1))
    .min(1, "At least one topic is required"),
  frequency: scheduleFrequencySchema,
  sources: z
    .array(z.string().trim().min(1))
    .min(1, "Select at least one source"),
});

export type ScheduleFrequency = z.infer<typeof scheduleFrequencySchema>;
export type ScheduleInput = z.infer<typeof scheduleInputSchema>;
export type ScheduleDepth = "quick" | "standard" | "deep";

/** `GET /api/v1/schedules` item (backend `ScheduleOut`). */
export type ResearchSchedule = ScheduleInput & {
  id: string;
  depth?: ScheduleDepth;
  is_active: boolean;
  last_run: string | null;
  /** Next 07:00 UTC run; null while paused. */
  next_run?: string | null;
  created_at: string;
  updated_at: string;
};

export type SchedulePatch = Partial<ScheduleInput> & { is_active?: boolean };

// ---------------------------------------------------------------------------
// Mock mode only (NEXT_PUBLIC_USE_MOCK=true): an in-memory list for this tab.
// ---------------------------------------------------------------------------

let mockSchedules: ResearchSchedule[] = [];

function nextSevenUtc(): string {
  const d = new Date();
  d.setUTCHours(7, 0, 0, 0);
  if (d.getTime() <= Date.now()) d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString();
}

function mockCreate(input: ScheduleInput): ResearchSchedule {
  const now = new Date().toISOString();
  const schedule: ResearchSchedule = {
    ...input,
    id: crypto.randomUUID(),
    depth: "standard",
    is_active: true,
    last_run: null,
    next_run: nextSevenUtc(),
    created_at: now,
    updated_at: now,
  };
  mockSchedules = [schedule, ...mockSchedules];
  return schedule;
}

function mockUpdate(id: string, patch: SchedulePatch): ResearchSchedule {
  const found = mockSchedules.find((s) => s.id === id);
  if (!found) throw new Error("Schedule not found");
  const updated: ResearchSchedule = {
    ...found,
    ...patch,
    updated_at: new Date().toISOString(),
  };
  updated.next_run = updated.is_active ? nextSevenUtc() : null;
  mockSchedules = mockSchedules.map((s) => (s.id === id ? updated : s));
  return updated;
}

/** Test helper: forget mock schedules. */
export function resetMockSchedules(): void {
  mockSchedules = [];
}

// ---------------------------------------------------------------------------
// API
// ---------------------------------------------------------------------------

const BASE = "/api/v1/schedules";

export async function listSchedules(): Promise<ResearchSchedule[]> {
  if (shouldUseMock()) return [...mockSchedules];
  const data = await apiFetch<ResearchSchedule[]>(BASE);
  return Array.isArray(data) ? data : [];
}

export async function createSchedule(input: ScheduleInput): Promise<ResearchSchedule> {
  if (shouldUseMock()) return mockCreate(input);
  return apiFetch<ResearchSchedule>(BASE, { method: "POST", body: JSON.stringify(input) });
}

export async function updateSchedule(
  id: string,
  patch: SchedulePatch,
): Promise<ResearchSchedule> {
  if (shouldUseMock()) return mockUpdate(id, patch);
  return apiFetch<ResearchSchedule>(`${BASE}/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export async function deleteSchedule(id: string): Promise<void> {
  if (shouldUseMock()) {
    mockSchedules = mockSchedules.filter((s) => s.id !== id);
    return;
  }
  await apiFetch<void>(`${BASE}/${encodeURIComponent(id)}`, { method: "DELETE" });
}

/** Queue a run now instead of waiting for 07:00 UTC. */
export async function runScheduleNow(id: string): Promise<void> {
  if (shouldUseMock()) {
    mockUpdate(id, {});
    return;
  }
  await apiFetch<{ queued: boolean }>(`${BASE}/${encodeURIComponent(id)}/run`, {
    method: "POST",
  });
}
