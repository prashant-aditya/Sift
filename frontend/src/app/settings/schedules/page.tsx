"use client";

import {
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type Ref,
} from "react";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { Controller, useForm } from "react-hook-form";
import {
  CalendarClock,
  CircleCheck,
  Clock,
  Globe,
  Loader2,
  Pause,
  Pencil,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { toast } from "sonner";

import { apiErrorMessage } from "@/lib/api";
import {
  createSchedule as apiCreateSchedule,
  deleteSchedule as apiDeleteSchedule,
  listSchedules,
  runScheduleNow,
  scheduleFrequencySchema,
  updateSchedule,
  type ResearchSchedule,
  type ScheduleFrequency,
  type ScheduleInput,
  type SchedulePatch,
} from "@/lib/schedules";
import type { SourceConfig } from "@/lib/constants";
import { useSources } from "@/hooks/useSources";
import { EmptyState } from "@/components/shared/EmptyState";
import { Segmented } from "@/components/shared/Segmented";
import { SOURCE_TINT, SourceChip } from "@/components/shared/SourceChip";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Switch } from "@/components/ui/switch";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

const scheduleFormSchema = z.object({
  query_template: z.string().trim().min(1, "Write the question to run"),
  topics: z.array(z.string()).min(1, "Add at least one topic"),
  frequency: scheduleFrequencySchema,
  sources: z.array(z.string()).min(1, "Select at least one source"),
});

type ScheduleFormValues = z.infer<typeof scheduleFormSchema>;

const FREQUENCIES: { value: ScheduleFrequency; label: string }[] = [
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
];

const fieldClass = "h-10 rounded-xl bg-surface-2 px-3 text-sm";

function parseTopics(raw: string): string[] {
  return raw
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
}

function fmtTime(iso: string | null | undefined, empty: string): string {
  if (!iso) return empty;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/** Topic chips plus a text box; Enter or a comma adds what's typed. */
interface TopicsInputHandle {
  /** Adds the topic still being typed, if any. */
  flush: () => void;
}

/**
 * Topic chips. Typed text becomes a chip on Enter or a comma, and on save via
 * `handle.flush()`, but not on blur: adding a chip can grow the field, and
 * doing that while a click elsewhere is under way moves the clicked control
 * away before the mouse is released, so the click is lost.
 */
function TopicsInput({
  id,
  value,
  onChange,
  invalid,
  describedBy,
  handle,
}: {
  id: string;
  value: string[];
  onChange: (topics: string[]) => void;
  invalid: boolean;
  describedBy?: string;
  handle?: Ref<TopicsInputHandle>;
}) {
  const [draft, setDraft] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  const commit = (text: string) => {
    const added = parseTopics(text);
    setDraft("");
    if (!added.length) return;
    onChange([...new Set([...value, ...added])]);
  };

  useImperativeHandle(handle, () => ({ flush: () => commit(draft) }));

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && draft.trim()) {
      e.preventDefault();
      commit(draft);
    } else if (e.key === "Backspace" && !draft && value.length) {
      onChange(value.slice(0, -1));
    }
  };

  return (
    <div
      className={cn(
        "flex min-h-10 flex-wrap items-center gap-1.5 rounded-xl border bg-surface-2 px-2 py-1.5 focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring/50",
        invalid && "border-destructive",
      )}
      onClick={() => inputRef.current?.focus()}
    >
      {value.map((t) => (
        <span
          key={t}
          className="inline-flex h-6 items-center gap-1 rounded-full border bg-raised pr-1 pl-2.5 text-xs"
        >
          {t}
          <button
            type="button"
            onClick={() => onChange(value.filter((x) => x !== t))}
            aria-label={`Remove topic ${t}`}
            className="inline-flex size-4 items-center justify-center rounded-full text-muted-foreground hover:text-foreground"
          >
            <X className="size-3" aria-hidden="true" />
          </button>
        </span>
      ))}
      <input
        ref={inputRef}
        id={id}
        value={draft}
        onChange={(e) => {
          const next = e.target.value;
          if (next.includes(",")) commit(next);
          else setDraft(next);
        }}
        onKeyDown={onKeyDown}
        placeholder={value.length ? "Add another topic" : "Add a topic, press Enter"}
        aria-invalid={invalid || undefined}
        aria-describedby={describedBy}
        className="h-7 min-w-[140px] flex-1 bg-transparent px-1 text-[13px] outline-none placeholder:text-muted-foreground"
      />
    </div>
  );
}

function ScheduleForm({
  submitLabel,
  defaultValues,
  onSubmit,
  submitting,
  onCancel,
}: {
  submitLabel: string;
  defaultValues?: Partial<ScheduleFormValues>;
  onSubmit: (input: ScheduleInput) => Promise<boolean>;
  submitting: boolean;
  onCancel?: () => void;
}) {
  // Unique per form: the create form and the edit dialog are on screen together.
  const uid = useId();
  const ids = {
    template: `${uid}-template`,
    topics: `${uid}-topics`,
    topicsHint: `${uid}-topics-hint`,
    frequencyHint: `${uid}-frequency-hint`,
  };
  const empty = useMemo<ScheduleFormValues>(
    () => ({ query_template: "", topics: [], frequency: "daily", sources: [], ...defaultValues }),
    [defaultValues],
  );
  const {
    register,
    handleSubmit,
    control,
    formState: { errors },
    reset,
  } = useForm<ScheduleFormValues>({
    resolver: zodResolver(scheduleFormSchema),
    defaultValues: empty,
  });

  useEffect(() => {
    reset(empty);
  }, [empty, reset]);

  const { sources } = useSources();
  const topicsHandle = useRef<TopicsInputHandle>(null);
  const submit = handleSubmit(async (values) => {
    const ok = await onSubmit({
      query_template: values.query_template.trim(),
      topics: values.topics,
      frequency: values.frequency,
      sources: values.sources,
    });
    if (ok && !defaultValues) reset(empty);
  });

  return (
    <form
      className="flex flex-col gap-[18px]"
      onSubmit={(e) => {
        // A topic still in the box counts, as if Enter had been pressed.
        topicsHandle.current?.flush();
        void submit(e);
      }}
    >
      <div className="flex flex-col gap-2">
        <label className="text-[13px] font-medium" htmlFor={ids.template}>
          Question
        </label>
        <Input
          id={ids.template}
          className={fieldClass}
          placeholder="e.g. What changed in {topic} this week?"
          {...register("query_template")}
          aria-invalid={!!errors.query_template}
        />
        {errors.query_template && (
          <p className="text-xs text-destructive">{errors.query_template.message}</p>
        )}
      </div>

      <div className="flex flex-col gap-2">
        <label className="text-[13px] font-medium" htmlFor={ids.topics}>
          Topics
        </label>
        <Controller
          name="topics"
          control={control}
          render={({ field }) => (
            <TopicsInput
              handle={topicsHandle}
              id={ids.topics}
              value={field.value ?? []}
              onChange={field.onChange}
              invalid={!!errors.topics}
              describedBy={ids.topicsHint}
            />
          )}
        />
        {errors.topics && <p className="text-xs text-destructive">{errors.topics.message}</p>}
        <p id={ids.topicsHint} className="text-xs text-muted-foreground">
          Each run replaces <span className="font-mono text-orchid">{"{topic}"}</span> with one topic.
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <span className="text-[13px] font-medium">Frequency</span>
        <Controller
          name="frequency"
          control={control}
          render={({ field }) => (
            <Segmented
              label="Frequency"
              value={field.value}
              options={FREQUENCIES}
              onChange={(v) => field.onChange(v)}
            />
          )}
        />
        <p id={ids.frequencyHint} className="text-xs text-muted-foreground">
          Runs at 07:00 UTC. Weekly runs a week after the last run.
        </p>
      </div>

      <div className="flex flex-col gap-2">
        <span className="text-[13px] font-medium">Sources</span>
        <Controller
          name="sources"
          control={control}
          render={({ field }) => (
            <div role="group" aria-label="Sources" className="flex flex-wrap gap-2">
              {sources.map((s) => {
                const checked = field.value?.includes(s.name) ?? false;
                return (
                  <SourceChip
                    key={s.name}
                    source={s}
                    role="checkbox"
                    size="sm"
                    checked={checked}
                    onToggle={() => {
                      const next = new Set(field.value ?? []);
                      if (checked) next.delete(s.name);
                      else next.add(s.name);
                      field.onChange(sources.map((x) => x.name).filter((n) => next.has(n)));
                    }}
                  />
                );
              })}
            </div>
          )}
        />
        {errors.sources && <p className="text-xs text-destructive">{errors.sources.message}</p>}
      </div>

      <div className="flex flex-wrap gap-2.5 pt-1">
        <Button type="submit" disabled={submitting} className="h-10 rounded-xl px-5">
          {submitting && <Loader2 className="animate-spin" aria-hidden="true" />}
          {submitLabel}
        </Button>
        {onCancel && (
          <Button type="button" variant="ghost" className="h-10 rounded-xl" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

function SourceIcons({ names, byName }: { names: string[]; byName: Map<string, SourceConfig> }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      {names.map((n) => {
        const s = byName.get(n);
        const Icon = s?.icon ?? Globe;
        const label = s?.displayName ?? n;
        return (
          <span key={n} title={label} className="inline-flex">
            <Icon className={cn("size-3.5", SOURCE_TINT[n] ?? "text-muted-foreground")} aria-hidden="true" />
            <span className="sr-only">{label}</span>
          </span>
        );
      })}
    </span>
  );
}

/** The question with its {topic} placeholder picked out. */
function Template({ text }: { text: string }) {
  const parts = text.split(/(\{topic\})/g);
  return (
    <>
      {parts.map((p, i) =>
        p === "{topic}" ? (
          <span key={i} className="font-mono text-[13px] text-orchid">
            {p}
          </span>
        ) : (
          <span key={i}>{p}</span>
        ),
      )}
    </>
  );
}

export default function SchedulesPage() {
  const [schedules, setSchedules] = useState<ResearchSchedule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const { sources } = useSources();
  const byName = useMemo(() => new Map(sources.map((s) => [s.name, s])), [sources]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSchedules(await listSchedules());
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't load your schedules."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const editingSchedule = useMemo(
    () => schedules.find((s) => s.id === editingId) ?? null,
    [schedules, editingId],
  );
  const editDefaults = useMemo(
    () =>
      editingSchedule
        ? {
            query_template: editingSchedule.query_template,
            topics: editingSchedule.topics,
            frequency: editingSchedule.frequency,
            sources: editingSchedule.sources,
          }
        : undefined,
    [editingSchedule],
  );

  const createSchedule = useCallback(async (input: ScheduleInput) => {
    setCreating(true);
    setError(null);
    try {
      const created = await apiCreateSchedule(input);
      setSchedules((prev) => [created, ...prev]);
      toast.success("Schedule created", {
        description: `First run ${fmtTime(created.next_run, "soon")}.`,
      });
      return true;
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't create the schedule."));
      return false;
    } finally {
      setCreating(false);
    }
  }, []);

  const patchSchedule = useCallback(async (id: string, patch: SchedulePatch) => {
    const updated = await updateSchedule(id, patch);
    setSchedules((prev) => prev.map((s) => (s.id === id ? updated : s)));
    return updated;
  }, []);

  const runNow = useCallback(async (schedule: ResearchSchedule) => {
    setError(null);
    try {
      await runScheduleNow(schedule.id);
      toast.success("Run started", {
        description: "You'll get a notification when the briefing is ready.",
      });
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't start the run."));
    }
  }, []);

  const deleteSchedule = useCallback(async (id: string) => {
    const ok = window.confirm("Delete this schedule?");
    if (!ok) return;
    setError(null);
    try {
      await apiDeleteSchedule(id);
      setSchedules((prev) => prev.filter((s) => s.id !== id));
      toast.success("Schedule deleted");
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't delete the schedule."));
    }
  }, []);

  return (
    <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-[22px] px-5 pt-7 pb-8 md:px-8 lg:px-10">
      <div>
        <h1 className="font-serif text-[36px] leading-[1.1] font-normal tracking-[-0.01em]">
          Scheduled research
        </h1>
        <p className="mt-1.5 text-sm text-muted-foreground">
          Sift reruns these at 07:00 UTC, saves each run as a session and tells you what changed.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center gap-3 rounded-xl border border-destructive/40 bg-destructive/10 px-4 py-2.5 text-sm text-destructive"
        >
          <span className="min-w-0 flex-1">{error}</span>
          <Button variant="ghost" size="sm" onClick={() => void load()}>
            <RotateCcw aria-hidden="true" />
            Retry
          </Button>
        </div>
      )}

      <div className="flex flex-wrap items-start gap-5">
        <section aria-label="Schedules" className="min-w-0 flex-[999_1_480px]">
          {loading ? (
            <div className="flex flex-col gap-3.5" aria-busy="true">
              {Array.from({ length: 2 }, (_, i) => (
                <Skeleton key={i} className="h-[164px] rounded-card" />
              ))}
            </div>
          ) : schedules.length === 0 ? (
            <EmptyState
              icon={CalendarClock}
              title="No schedules yet"
              description="Create one to get a research briefing every day or week."
            />
          ) : (
            <ul className="flex flex-col gap-3.5" aria-label="Your schedules">
              {schedules.map((s) => (
                <li
                  key={s.id}
                  data-spotlight
                  className="flex flex-col gap-3 rounded-card border bg-card px-5 py-[18px]"
                >
                  <div className="flex flex-wrap items-center gap-2.5">
                    {s.is_active ? (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-success/40 px-2.5 py-0.5 text-[11px] text-success">
                        <CircleCheck className="size-3" aria-hidden="true" />
                        Active
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] text-muted-foreground">
                        <Pause className="size-3" aria-hidden="true" />
                        Paused
                      </span>
                    )}
                    <span className="meta-label">
                      {s.frequency} · {s.depth ?? "standard"}
                    </span>
                    <div className="ml-auto flex items-center gap-1">
                      <Button variant="ghost" size="sm" onClick={() => void runNow(s)}>
                        <RotateCcw aria-hidden="true" />
                        Run now
                      </Button>
                      <span className="mx-1.5 inline-flex items-center">
                        <Switch
                          checked={s.is_active}
                          onCheckedChange={async (next) => {
                            try {
                              await patchSchedule(s.id, { is_active: Boolean(next) });
                              toast.success(next ? "Schedule resumed" : "Schedule paused");
                            } catch (e) {
                              setError(apiErrorMessage(e, "Couldn't update the schedule."));
                            }
                          }}
                          aria-label={s.is_active ? "Pause schedule" : "Resume schedule"}
                        />
                      </span>
                      <Dialog
                        open={editingId === s.id}
                        onOpenChange={(open) => setEditingId(open ? s.id : null)}
                      >
                        <DialogTrigger
                          render={<Button variant="ghost" size="icon-sm" aria-label="Edit schedule" />}
                        >
                          <Pencil className="size-4" aria-hidden="true" />
                        </DialogTrigger>
                        <DialogContent className="sm:max-w-lg">
                          <DialogHeader>
                            <DialogTitle>Edit schedule</DialogTitle>
                            <DialogDescription>
                              Change the question, topics, frequency or sources.
                            </DialogDescription>
                          </DialogHeader>
                          {editingSchedule && (
                            <ScheduleForm
                              submitLabel={savingEdit ? "Saving…" : "Save changes"}
                              submitting={savingEdit}
                              defaultValues={editDefaults}
                              onCancel={() => setEditingId(null)}
                              onSubmit={async (input) => {
                                setSavingEdit(true);
                                setError(null);
                                try {
                                  await patchSchedule(editingSchedule.id, input);
                                  setEditingId(null);
                                  toast.success("Schedule saved");
                                  return true;
                                } catch (e) {
                                  setError(apiErrorMessage(e, "Couldn't save the schedule."));
                                  return false;
                                } finally {
                                  setSavingEdit(false);
                                }
                              }}
                            />
                          )}
                        </DialogContent>
                      </Dialog>
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        onClick={() => void deleteSchedule(s.id)}
                        aria-label="Delete schedule"
                        className="hover:text-destructive"
                      >
                        <Trash2 className="size-4" aria-hidden="true" />
                      </Button>
                    </div>
                  </div>

                  <p className="text-[15px] font-medium break-words">
                    <Template text={s.query_template} />
                  </p>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {s.topics.map((t) => (
                      <span key={t} className="rounded-full border bg-raised px-2.5 py-0.5 text-xs">
                        {t}
                      </span>
                    ))}
                    <span className="ml-auto">
                      <SourceIcons names={s.sources} byName={byName} />
                    </span>
                  </div>

                  <div className="flex flex-wrap gap-x-6 gap-y-2 border-t pt-2.5 text-xs text-muted-foreground">
                    <span className="inline-flex items-center gap-1.5">
                      <Clock className="size-3.5" aria-hidden="true" />
                      Next run:{" "}
                      <span className="text-foreground">
                        {s.is_active ? fmtTime(s.next_run, "—") : "Paused"}
                      </span>
                    </span>
                    <span className="inline-flex items-center gap-1.5">
                      <CalendarClock className="size-3.5" aria-hidden="true" />
                      Last run: {fmtTime(s.last_run, "Never")}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <aside aria-labelledby="new-schedule" className="w-full max-w-full flex-[1_1_360px]">
          <div className="flex flex-col gap-[18px] rounded-panel border bg-surface-2 p-[22px]">
            <div>
              <h2 id="new-schedule" className="text-[17px] font-semibold">
                New schedule
              </h2>
              <p className="mt-1.5 text-[13px] text-muted-foreground">
                Use <span className="font-mono text-orchid">{"{topic}"}</span> in the question; it runs
                once per topic.
              </p>
            </div>
            <ScheduleForm
              submitLabel={creating ? "Creating…" : "Create schedule"}
              submitting={creating}
              onSubmit={createSchedule}
            />
          </div>
        </aside>
      </div>
    </div>
  );
}
