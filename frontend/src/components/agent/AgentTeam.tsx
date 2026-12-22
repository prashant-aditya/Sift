"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight } from "lucide-react";

import { Segmented } from "@/components/shared/Segmented";
import { AGENT_CONFIG, listAgents } from "@/lib/agents";
import { ROUTES } from "@/lib/constants";
import { cn } from "@/lib/utils";
import type { AgentType } from "@/types/agent";

/** What each agent does; mirrors the backend (app/agents/coordinator.py and specialists/). */
const AGENTS: { type: AgentType; role: string; fact: string; value: string }[] = [
  {
    type: "coordinator",
    role: "Reads your question, decides who should work on it and writes the final cited answer. Researches focused questions alone.",
    fact: "Searches",
    value: "Every source you pick",
  },
  {
    type: "academic",
    role: "Looks for papers and reference works: how results were obtained, measured numbers and the theory behind them.",
    fact: "Prefers",
    value: "arXiv, Wikipedia",
  },
  {
    type: "practitioner",
    role: "Looks for what happens in practice: production experience, costs, failures and lessons learned.",
    fact: "Prefers",
    value: "Reddit, Hacker News, DuckDuckGo, Stack Overflow",
  },
  {
    type: "factcheck",
    role: "Takes the other agents' key claims and marks each one supported, contradicted or unclear.",
    fact: "Checks",
    value: "Up to 3 claims per run",
  },
];

type Kind = "focused" | "comparison" | "theory" | "howto";

/** Who works on each kind of question (ROUTES in the backend's coordinator). */
const KINDS: { value: Kind; label: string; team: AgentType[]; example: string }[] = [
  {
    value: "comparison",
    label: "Comparison",
    team: ["coordinator", "academic", "practitioner", "factcheck"],
    example: "Kafka vs RabbitMQ for event sourcing",
  },
  { value: "theory", label: "Theory", team: ["coordinator", "academic"], example: "Why does Raft need a leader?" },
  {
    value: "howto",
    label: "How-to",
    team: ["coordinator", "practitioner"],
    example: "How do I tune PostgreSQL autovacuum in production?",
  },
  { value: "focused", label: "Focused", team: ["coordinator"], example: "What is a Bloom filter?" },
];

/** The four agents, and which of them a kind of question gets. */
export function AgentTeam() {
  const [kind, setKind] = useState<Kind>("comparison");
  const { team, example } = KINDS.find((k) => k.value === kind) ?? KINDS[0];

  return (
    <section aria-labelledby="team-h" className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div>
          <h2 id="team-h" className="text-[15px] font-semibold">Who works on your question</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">Pick a kind of question to see its team.</p>
        </div>
        <Segmented
          label="Kind of question"
          value={kind}
          options={KINDS.map(({ value, label }) => ({ value, label }))}
          onChange={setKind}
          className="[&_button]:px-2.5 sm:[&_button]:px-4"
        />
      </div>

      <ul aria-label="Agents" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {AGENTS.map(({ type, role, fact, value }) => {
          const { label, icon: Icon, iconClass } = AGENT_CONFIG[type];
          const works = team.includes(type);
          return (
            <li
              key={type}
              data-spotlight
              data-works={works}
              className={cn(
                "flex flex-col gap-3 rounded-card border bg-card p-5 transition-[border-color,box-shadow] duration-300",
                works && "border-primary/60 shadow-[0_0_36px_-14px_var(--ring)]",
              )}
            >
              <div className="flex items-center gap-2.5">
                <span className={cn("grid size-9 shrink-0 place-items-center rounded-full", iconClass)} aria-hidden="true">
                  <Icon className="size-[18px]" strokeWidth={1.75} />
                </span>
                <h3 className="text-[15px] font-semibold">{label}</h3>
                <span className={cn("ml-auto text-[11px]", works ? "text-orchid" : "text-muted-foreground")}>
                  {works ? "Takes part" : "Not needed"}
                </span>
              </div>
              <p className="text-[13px] leading-relaxed text-muted-foreground">{role}</p>
              <p className="mt-auto border-t pt-3 text-xs">
                <span className="text-muted-foreground">{fact}: </span>
                {value}
              </p>
            </li>
          );
        })}
      </ul>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px]">
        <p role="status" className="text-muted-foreground">
          {listAgents(team)} {team.length === 1 ? "works" : "work"} on a question like “{example}”
        </p>
        <Link
          href={`${ROUTES.home}?${new URLSearchParams({ depth: "deep", q: example })}`}
          className="group/try inline-flex items-center gap-1.5 rounded-sm text-orchid underline-offset-4 hover:underline"
        >
          Try this question
          <ArrowRight className="size-3.5 transition-transform group-hover/try:translate-x-0.5 motion-reduce:transition-none" aria-hidden="true" />
        </Link>
      </div>
    </section>
  );
}
