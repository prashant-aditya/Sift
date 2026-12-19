"use client";

import { useCallback, useEffect, useId, useMemo, useState } from "react";
import Link from "next/link";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { Controller, useForm } from "react-hook-form";
import { CalendarClock, Edit2, Play, Trash2 } from "lucide-react";
import { toast } from "sonner";

import { ROUTES } from "@/lib/constants";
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
import { useSources } from "@/hooks/useSources";
import { EmptyState } from "@/components/shared/EmptyState";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";

const scheduleFormSchema = z.object({
  query_template: z.string().trim().min(1, "Query template is required"),
  topics_raw: z.string().trim().min(1, "At least one topic is required"),
  frequency: scheduleFrequencySchema,
  sources: z.array(z.string()).min(1, "Select at least one source"),
});

type ScheduleFormValues = z.infer<typeof scheduleFormSchema>;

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

function ScheduleForm({
  submitLabel,
  defaultValues,
  onSubmit,
  submitting,
}: {
  submitLabel: string;
  defaultValues?: Partial<ScheduleFormValues>;
  onSubmit: (input: ScheduleInput) => Promise<void>;
  submitting: boolean;
}) {
  // Unique per form: the create form and the edit dialog are on screen together.
  const uid = useId();
  const ids = {
    template: `${uid}-template`,
    topics: `${uid}-topics`,
    frequency: `${uid}-frequency`,
  };
  const {
    register,
    handleSubmit,
    control,
    formState: { errors },
    reset,
  } = useForm<ScheduleFormValues>({
    resolver: zodResolver(scheduleFormSchema),
    defaultValues: {
      query_template: "",
      topics_raw: "",
      frequency: "daily",
      sources: [],
      ...defaultValues,
    },
  });

  useEffect(() => {
    reset({
      query_template: "",
      topics_raw: "",
      frequency: "daily",
      sources: [],
      ...defaultValues,
    });
  }, [defaultValues, reset]);

  const { sources } = useSources();
  const sourceOptions = useMemo(() => sources.map((s) => s.name), [sources]);

  return (
    <form
      className="grid gap-4"
      onSubmit={handleSubmit(async (values) => {
        const input: ScheduleInput = {
          query_template: values.query_template.trim(),
          topics: parseTopics(values.topics_raw),
          frequency: values.frequency,
          sources: values.sources,
        };
        await onSubmit(input);
      })}
    >
      <div className="grid gap-1.5">
        <label className="text-sm font-medium" htmlFor={ids.template}>
          Query template
        </label>
        <Input
          id={ids.template}
          placeholder='e.g. "Latest developments in {topic}"'
          {...register("query_template")}
          aria-invalid={!!errors.query_template}
        />
        {errors.query_template && (
          <p className="text-xs text-destructive">{errors.query_template.message}</p>
        )}
      </div>

      <div className="grid gap-1.5">
        <label className="text-sm font-medium" htmlFor={ids.topics}>
          Topics
        </label>
        <Input
          id={ids.topics}
          placeholder="e.g. RAG systems, vector databases"
          {...register("topics_raw")}
          aria-invalid={!!errors.topics_raw}
        />
        {errors.topics_raw && (
          <p className="text-xs text-destructive">{errors.topics_raw.message}</p>
        )}
        <p className="text-xs text-muted-foreground">
          Comma-separated. Each run replaces <span className="font-mono">{"{topic}"}</span> in
          your template.
        </p>
      </div>

      <div className="grid gap-1.5">
        <span className="text-sm font-medium" id={ids.frequency}>
          Frequency
        </span>
        <Controller
          name="frequency"
          control={control}
          render={({ field }) => (
            <Select
              value={field.value}
              onValueChange={(v) => field.onChange(v as ScheduleFrequency)}
            >
              <SelectTrigger className="w-full" aria-labelledby={ids.frequency}>
                <SelectValue placeholder="Select frequency" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="daily">Daily at 07:00 UTC</SelectItem>
                <SelectItem value="weekly">Weekly at 07:00 UTC</SelectItem>
              </SelectContent>
            </Select>
          )}
        />
        {errors.frequency && (
          <p className="text-xs text-destructive">{errors.frequency.message}</p>
        )}
      </div>

      <div className="grid gap-2">
        <div>
          <p className="text-sm font-medium">Sources</p>
          {errors.sources && (
            <p className="mt-1 text-xs text-destructive">{errors.sources.message}</p>
          )}
        </div>

        <Controller
          name="sources"
          control={control}
          render={({ field }) => (
            <div className="grid gap-2 sm:grid-cols-2">
              {sources.map((s) => {
                const checked = field.value?.includes(s.name) ?? false;
                const unavailable = s.available === false;
                return (
                  <label
                    key={s.name}
                    title={unavailable ? (s.unavailableReason ?? "Unavailable") : undefined}
                    className="flex items-center gap-2 rounded-lg border border-border/60 bg-card/40 px-3 py-2 has-[:disabled]:opacity-50"
                  >
                    <Checkbox
                      disabled={unavailable && !checked}
                      checked={checked}
                      onCheckedChange={(next) => {
                        const nextChecked = Boolean(next);
                        const set = new Set(field.value ?? []);
                        if (nextChecked) set.add(s.name);
                        else set.delete(s.name);
                        field.onChange(Array.from(set).filter((x) => sourceOptions.includes(x)));
                      }}
                      aria-label={`${s.displayName} source`}
                    />
                    <span className="text-sm">{s.displayName}</span>
                  </label>
                );
              })}
            </div>
          )}
        />
      </div>

      <div className="flex items-center justify-end gap-2">
        <Button type="submit" disabled={submitting}>
          {submitLabel}
        </Button>
      </div>
    </form>
  );
}

export default function SchedulesPage() {
  const [schedules, setSchedules] = useState<ResearchSchedule[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);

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

  const createSchedule = useCallback(
    async (input: ScheduleInput) => {
      setCreating(true);
      setError(null);
      try {
        const created = await apiCreateSchedule(input);
        setSchedules((prev) => [created, ...prev]);
        toast.success("Schedule created", {
          description: `First run ${fmtTime(created.next_run, "soon")}.`,
        });
      } catch (e) {
        setError(apiErrorMessage(e, "Couldn't create the schedule."));
      } finally {
        setCreating(false);
      }
    },
    [],
  );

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

  const deleteSchedule = useCallback(
    async (id: string) => {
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
    },
    [],
  );

  return (
    <div className="mx-auto w-full max-w-4xl p-6">
      <div className="mb-6 flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Research schedules</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Create daily or weekly briefings across your favorite sources.
          </p>
        </div>

        <Link href={ROUTES.settings}>
          <Button variant="outline">Back to settings</Button>
        </Link>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="h-fit">
          <CardHeader>
            <CardTitle>Create schedule</CardTitle>
            <CardDescription>
              Define a template and topics; Sift will run it on a cadence.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ScheduleForm
              submitLabel={creating ? "Creating..." : "Create schedule"}
              submitting={creating}
              onSubmit={createSchedule}
            />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Existing schedules</CardTitle>
            <CardDescription>Manage, pause, edit, or delete schedules.</CardDescription>
          </CardHeader>
          <CardContent>
            {error && (
              <div className="mb-3 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
                {error}
              </div>
            )}

            {loading ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : schedules.length === 0 ? (
              <EmptyState
                compact
                icon={CalendarClock}
                title="No schedules yet"
                description="Create one to get a research briefing every day or week."
              />
            ) : (
              <ul className="grid gap-3" aria-label="Your schedules">
                {schedules.map((s) => (
                  <li
                    key={s.id}
                    className="rounded-lg border border-border/60 bg-card/40 px-4 py-3"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 space-y-1">
                        <p className="truncate font-medium" title={s.query_template}>
                          {s.query_template}
                        </p>
                        <div className="flex flex-wrap gap-1">
                          {s.topics.map((t) => (
                            <Badge key={t} variant="secondary">
                              {t}
                            </Badge>
                          ))}
                        </div>
                        <dl className="grid grid-cols-[auto_1fr] gap-x-2 text-xs text-muted-foreground">
                          <dt className="font-medium text-foreground/80">Runs</dt>
                          <dd className="capitalize">{s.frequency}</dd>
                          <dt className="font-medium text-foreground/80">Next</dt>
                          <dd>{s.is_active ? fmtTime(s.next_run, "—") : "Paused"}</dd>
                          <dt className="font-medium text-foreground/80">Last</dt>
                          <dd>{fmtTime(s.last_run, "Never")}</dd>
                        </dl>
                      </div>

                      <div className="flex items-center gap-2">
                        <div className="flex items-center gap-2">
                          <span className="sr-only">
                            {s.is_active ? "Active schedule" : "Paused schedule"}
                          </span>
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
                        </div>

                        <Dialog
                          open={editingId === s.id}
                          onOpenChange={(open) => setEditingId(open ? s.id : null)}
                        >
                          <DialogTrigger
                            render={
                              <Button
                                variant="outline"
                                size="icon-sm"
                                aria-label="Edit schedule"
                              />
                            }
                          >
                            <Edit2 className="size-4" />
                          </DialogTrigger>
                          <DialogContent className="sm:max-w-lg">
                            <DialogHeader>
                              <DialogTitle>Edit schedule</DialogTitle>
                              <DialogDescription>
                                Update your template, topics, frequency, or sources.
                              </DialogDescription>
                            </DialogHeader>

                            {editingSchedule && (
                              <ScheduleForm
                                submitLabel={savingEdit ? "Saving..." : "Save changes"}
                                submitting={savingEdit}
                                defaultValues={{
                                  query_template: editingSchedule.query_template,
                                  topics_raw: editingSchedule.topics.join(", "),
                                  frequency: editingSchedule.frequency,
                                  sources: editingSchedule.sources,
                                }}
                                onSubmit={async (input) => {
                                  setSavingEdit(true);
                                  setError(null);
                                  try {
                                    await patchSchedule(editingSchedule.id, input);
                                    setEditingId(null);
                                    toast.success("Schedule saved");
                                  } catch (e) {
                                    setError(apiErrorMessage(e, "Couldn't save the schedule."));
                                  } finally {
                                    setSavingEdit(false);
                                  }
                                }}
                              />
                            )}
                          </DialogContent>
                        </Dialog>

                        <Button
                          variant="outline"
                          size="icon-sm"
                          onClick={() => void runNow(s)}
                          aria-label="Run schedule now"
                          title="Run now"
                        >
                          <Play className="size-4" />
                        </Button>

                        <Button
                          variant="destructive"
                          size="icon-sm"
                          onClick={() => void deleteSchedule(s.id)}
                          aria-label="Delete schedule"
                        >
                          <Trash2 className="size-4" />
                        </Button>
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
            )}

            <div className="mt-4 flex items-center justify-end">
              <Button variant="ghost" size="sm" onClick={() => void load()}>
                Refresh
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

