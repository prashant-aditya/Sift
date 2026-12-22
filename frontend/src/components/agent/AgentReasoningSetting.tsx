"use client";

import { Switch } from "@/components/ui/switch";
import { saveShowAgentReasoning, useShowAgentReasoning } from "@/lib/preferences";

/** The "Show agent reasoning" choice that every Deep run follows (saved in this browser). */
export function AgentReasoningSetting() {
  const show = useShowAgentReasoning();
  return (
    <label className="flex w-fit items-center gap-2.5 text-[13px]">
      <Switch
        checked={show}
        onCheckedChange={(next) => saveShowAgentReasoning(Boolean(next))}
        aria-label="Show agent reasoning"
      />
      Show agent reasoning
    </label>
  );
}
