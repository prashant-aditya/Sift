import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, CircleCheck, PenLine, Route, Search, type LucideIcon } from "lucide-react";

import { AgentReasoningSetting } from "@/components/agent/AgentReasoningSetting";
import { AgentTeam } from "@/components/agent/AgentTeam";
import { ROUTES } from "@/lib/constants";

export const metadata: Metadata = { title: "AI Agents — Sift" };

const STEPS: { icon: LucideIcon; title: string; text: string }[] = [
  { icon: Route, title: "Plan", text: "The coordinator reads the question and picks the agents for it." },
  {
    icon: Search,
    title: "Search and read",
    text: "Each agent searches, reads what came back and decides its next step: search again, reword, check a claim or look in your past research.",
  },
  {
    icon: CircleCheck,
    title: "Judge the evidence",
    text: "After every step an agent scores its confidence. It stops when the evidence is good enough, or at its limit: 8 steps and 150 seconds for an agent working alone, 4 steps and 75 seconds for each one in a team, unless your server sets its own.",
  },
  { icon: PenLine, title: "Answer", text: "The coordinator writes one answer from everything found, with a link to each source." },
];

export default function AgentsPage() {
  return (
    <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-10 px-5 pt-7 pb-14 md:px-8 lg:px-10">
      <header className="flex flex-wrap items-end justify-between gap-x-8 gap-y-5">
        <div className="max-w-[620px]">
          <h1 className="font-serif text-[36px] leading-[1.1] font-normal tracking-[-0.01em]">AI Agents</h1>
          <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">
            Deep research is run by agents. They plan the searches, read what comes back, check claims
            and stop when the evidence is good enough.
          </p>
        </div>
        <Link
          href={`${ROUTES.home}?depth=deep`}
          className="inline-flex h-10 items-center gap-2 rounded-full bg-primary px-5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
        >
          Start Deep research
          <ArrowRight className="size-4" aria-hidden="true" />
        </Link>
      </header>

      <AgentTeam />

      <section aria-labelledby="run-h" className="flex flex-col gap-4">
        <h2 id="run-h" className="text-[15px] font-semibold">How a Deep run works</h2>
        <ol className="grid grid-cols-1 gap-x-6 gap-y-7 sm:grid-cols-2 xl:grid-cols-4">
          {STEPS.map(({ icon: Icon, title, text }, i) => (
            <li key={title} className="flex flex-col gap-2 border-t border-primary/40 pt-4">
              <span className="flex items-center gap-2 text-sm font-semibold">
                <Icon className="size-4 text-orchid" aria-hidden="true" />
                {title}
                <span className="ml-auto font-mono text-[10px] font-normal text-muted-foreground">Step {i + 1}</span>
              </span>
              <span className="text-[13px] leading-relaxed text-muted-foreground">{text}</span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="see-h" className="flex flex-col gap-4">
        <h2 id="see-h" className="text-[15px] font-semibold">See what they did</h2>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div data-spotlight className="flex flex-col gap-3 rounded-card border bg-card p-5">
            <h3 className="text-sm font-semibold">While they work</h3>
            <p className="text-[13px] leading-relaxed text-muted-foreground">
              Turn this on to follow each step live during a Deep run. It is remembered in this browser.
            </p>
            <div className="mt-auto">
              <AgentReasoningSetting />
            </div>
          </div>
          <div data-spotlight className="flex flex-col gap-3 rounded-card border bg-card p-5">
            <h3 className="text-sm font-semibold">Afterwards</h3>
            <p className="text-[13px] leading-relaxed text-muted-foreground">
              Every Deep answer has a “View agent trace” button: each search, what it found and how sure the
              agent was. For past runs, open the session from your library.
            </p>
            <Link
              href={ROUTES.library}
              className="mt-auto inline-flex w-fit items-center gap-1.5 rounded-sm text-[13px] text-orchid underline-offset-4 hover:underline"
            >
              Open your library
              <ArrowRight className="size-3.5" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </section>
    </div>
  );
}
