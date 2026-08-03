"use client";

import { useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "framer-motion";
import { formatDistanceToNow } from "date-fns";
import {
  ChevronDown,
  ExternalLink,
  Network,
  Trash2,
  Wrench,
} from "lucide-react";

import { EmptyState } from "@/components/shared/empty-state";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useAgentsStore, type AgentRun, type RunStatus } from "@/store/agents-store";
import { cn } from "@/lib/utils";

const STATUS_STYLES: Record<RunStatus, string> = {
  running: "bg-nexus-cyan animate-pulse",
  completed: "bg-success",
  error: "bg-destructive",
  stopped: "bg-warning",
};

function duration(startedAt: number, endedAt?: number): string {
  const ms = (endedAt ?? Date.now()) - startedAt;
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function RunRow({ run, isFirst }: { run: AgentRun; isFirst: boolean }) {
  const [open, setOpen] = useState(false);
  const hasDetails =
    !!run.reasoning ||
    run.tokenCount !== undefined ||
    run.toolCallCount !== undefined;

  return (
    <div className={cn("bg-surface", !isFirst && "border-t")}>
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-accent/40"
      >
        <span
          className={cn("h-2 w-2 shrink-0 rounded-full", STATUS_STYLES[run.status])}
          aria-label={run.status}
        />
        <p className="min-w-0 flex-1 truncate text-[12.5px] text-foreground/90">
          {run.query}
        </p>
        {run.agentName && <Badge variant="primary">{run.agentName}</Badge>}
        {run.toolCallCount !== undefined && run.toolCallCount > 0 && (
          <span className="hidden items-center gap-1 font-mono text-[10.5px] text-subtle sm:inline-flex">
            <Wrench className="h-3 w-3" />
            {run.toolCallCount}
          </span>
        )}
        {run.modelUsed && (
          <span className="hidden font-mono text-[10.5px] text-subtle md:inline">
            {run.modelUsed}
          </span>
        )}
        <span className="font-mono text-[10.5px] tabular-nums text-subtle">
          {duration(run.startedAt, run.endedAt)}
        </span>
        <span className="hidden w-24 text-right text-[10.5px] text-subtle sm:inline">
          {formatDistanceToNow(run.startedAt, { addSuffix: true })}
        </span>
        <ChevronDown
          className={cn(
            "h-3.5 w-3.5 shrink-0 text-subtle transition-transform duration-200",
            open && "rotate-180",
          )}
        />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
            className="overflow-hidden"
          >
            <div className="space-y-2.5 border-t bg-background/40 px-3.5 py-3">
              <p className="text-[12px] leading-relaxed text-muted-foreground">
                {run.query}
              </p>
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-subtle">
                <span>
                  Status: <span className="text-muted-foreground">{run.status}</span>
                </span>
                <span>
                  Duration:{" "}
                  <span className="font-mono tabular-nums text-muted-foreground">
                    {duration(run.startedAt, run.endedAt)}
                  </span>
                </span>
                {run.tokenCount !== undefined && (
                  <span>
                    Tokens:{" "}
                    <span className="font-mono tabular-nums text-muted-foreground">
                      {run.tokenCount}
                    </span>
                  </span>
                )}
                {run.toolCallCount !== undefined && (
                  <span>
                    Tool calls:{" "}
                    <span className="font-mono tabular-nums text-muted-foreground">
                      {run.toolCallCount}
                    </span>
                  </span>
                )}
              </div>
              {run.reasoning ? (
                <p className="border-l-2 border-nexus-violet/40 pl-2.5 text-[11.5px] italic leading-relaxed text-muted-foreground">
                  {run.reasoning}
                </p>
              ) : (
                !hasDetails && (
                  <p className="text-[11px] text-subtle">
                    No extended telemetry for this run — reasoning, tokens,
                    and tool calls appear when the backend emits v2 stream
                    events.
                  </p>
                )
              )}
              <Button variant="ghost" size="xs" className="gap-1" asChild>
                <Link href={`/chat/${run.sessionId}`}>
                  <ExternalLink />
                  Open conversation
                </Link>
              </Button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function RunsList() {
  const runs = useAgentsStore((s) => s.runs);
  const clearRuns = useAgentsStore((s) => s.clearRuns);

  if (runs.length === 0) {
    return (
      <EmptyState
        icon={Network}
        title="No runs recorded yet"
        description="Every chat query is routed through the agent system — runs appear here in real time as you use Nexus."
      />
    );
  }

  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <h3 className="text-[11px] font-medium uppercase tracking-wider text-subtle">
          Execution history · {runs.length} runs
        </h3>
        <Button variant="ghost" size="xs" onClick={clearRuns} className="gap-1">
          <Trash2 />
          Clear
        </Button>
      </div>
      <div className="overflow-hidden rounded-lg border">
        {runs.map((run, index) => (
          <RunRow key={run.id} run={run} isFirst={index === 0} />
        ))}
      </div>
    </div>
  );
}
