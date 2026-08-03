"use client";

import dynamic from "next/dynamic";

import { Skeleton } from "@/components/ui/skeleton";
import { RunsList } from "@/features/agents/components/runs-list";

const AgentGraph = dynamic(
  () => import("@/features/agents/components/agent-graph"),
  {
    ssr: false,
    loading: () => <Skeleton className="h-[420px] w-full rounded-xl" />,
  },
);

export default function AgentsPage() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6">
      <header className="mb-5">
        <h2 className="font-display text-xl font-semibold tracking-tight">
          Agents
        </h2>
        <p className="mt-0.5 text-[13px] text-muted-foreground">
          The multi-agent system behind every answer — live while queries
          stream, with real execution history.
        </p>
      </header>

      <AgentGraph />

      <div className="mt-6">
        <RunsList />
      </div>
    </div>
  );
}
