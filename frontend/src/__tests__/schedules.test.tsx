import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn() }));
vi.mock("sonner", () => ({ toast }));

import SchedulesPage from "@/app/settings/schedules/page";
import { listSchedules, resetMockSchedules } from "@/lib/schedules";

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");
  resetMockSchedules();
});

afterEach(() => {
  vi.unstubAllEnvs();
  vi.clearAllMocks();
});

async function newScheduleForm() {
  render(<SchedulesPage />);
  return screen.findByRole("complementary", { name: "New schedule" });
}

describe("schedules: topics field", () => {
  it("keeps typed text in place when another control is clicked", async () => {
    const user = userEvent.setup();
    const form = await newScheduleForm();

    await user.type(within(form).getByLabelText("Topics"), "pgvector");
    await user.click(within(form).getByRole("checkbox", { name: "Wikipedia source" }));

    // Turning it into a chip on blur would grow the field and move the
    // control being clicked before the mouse is released.
    expect(within(form).queryByRole("button", { name: "Remove topic pgvector" })).toBeNull();
    expect(within(form).getByLabelText("Topics")).toHaveValue("pgvector");
    expect(within(form).getByRole("checkbox", { name: "Wikipedia source" })).toBeChecked();
  });

  it("saves a topic that is still being typed", async () => {
    const user = userEvent.setup();
    const form = await newScheduleForm();

    // "{{" types a literal "{" in user-event.
    await user.type(within(form).getByLabelText("Question"), "What changed in {{topic} this week?");
    await user.type(within(form).getByLabelText("Topics"), "pgvector");
    await user.click(within(form).getByRole("checkbox", { name: "Wikipedia source" }));
    await user.click(within(form).getByRole("button", { name: "Create schedule" }));

    await waitFor(async () => {
      const saved = await listSchedules();
      expect(saved).toHaveLength(1);
      expect(saved[0].topics).toEqual(["pgvector"]);
      expect(saved[0].sources).toEqual(["wikipedia"]);
    });
    // The form is empty again, ready for the next one.
    expect(within(form).getByLabelText("Topics")).toHaveValue("");
  });

  it("adds chips on Enter and on a comma", async () => {
    const user = userEvent.setup();
    const form = await newScheduleForm();
    const topics = within(form).getByLabelText("Topics");

    await user.type(topics, "kafka{Enter}rabbitmq,");
    expect(within(form).getByRole("button", { name: "Remove topic kafka" })).toBeInTheDocument();
    expect(within(form).getByRole("button", { name: "Remove topic rabbitmq" })).toBeInTheDocument();
    expect(topics).toHaveValue("");
  });
});
