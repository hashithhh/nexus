"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Check,
  ChevronDown,
  Loader2,
  Wrench,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export interface ToolCardData {
  tool: string;
  agentName?: string;
  input?: unknown;
  output?: unknown;
  isError?: boolean;
  durationMs?: number;
  status: "running" | "done" | "error";
}

function Payload({ label, value }: { label: string; value: unknown }) {
  if (value === undefined || value === null) return null;
  const textValue =
    typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <div className="min-w-0">
      <p className="mb-1 text-[10px] font-medium uppercase tracking-wider text-subtle">
        {label}
      </p>
      <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-background/60 p-2 font-mono text-[11px] leading-relaxed text-foreground/85">
        {textValue}
      </pre>
    </div>
  );
}

/** Collapsed tool-execution row with animated expand for input/output. */
export function ToolCard({ call }: { call: ToolCardData }) {
  const [open, setOpen] = useState(false);
  const expandable = call.input !== undefined || call.output !== undefined;

  return (
    <div className="overflow-hidden rounded-lg border bg-surface/70">
      <button
        onClick={() => expandable && setOpen((v) => !v)}
        aria-expanded={expandable ? open : undefined}
        className={cn(
          "flex h-9 w-full items-center gap-2.5 px-3 text-left",
          expandable && "transition-colors hover:bg-accent/50",
        )}
      >
        {call.status === "running" ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-nexus-cyan" />
        ) : call.status === "error" ? (
          <X className="h-3.5 w-3.5 text-destructive" />
        ) : (
          <Check className="h-3.5 w-3.5 text-success" />
        )}
        <Wrench className="h-3.5 w-3.5 text-muted-foreground" />
        <span className="font-mono text-[12px] text-foreground/90">
          {call.tool}
        </span>
        {call.agentName && (
          <Badge variant="outline" className="hidden sm:inline-flex">
            {call.agentName}
          </Badge>
        )}
        <span className="flex-1" />
        {call.durationMs !== undefined && (
          <span className="font-mono text-[10px] tabular-nums text-subtle">
            {call.durationMs < 1000
              ? `${call.durationMs}ms`
              : `${(call.durationMs / 1000).toFixed(1)}s`}
          </span>
        )}
        {call.status === "running" && (
          <span className="text-[10.5px] text-nexus-cyan">running</span>
        )}
        {expandable && (
          <ChevronDown
            className={cn(
              "h-3.5 w-3.5 text-subtle transition-transform duration-200",
              open && "rotate-180",
            )}
          />
        )}
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2, ease: "easeOut" }}
          >
            <div className="space-y-2 border-t px-3 py-2.5">
              <Payload label="Input" value={call.input} />
              <Payload label="Output" value={call.output} />
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function ToolCardList({ calls }: { calls: ToolCardData[] }) {
  if (calls.length === 0) return null;
  return (
    <div className="mb-3 space-y-1.5">
      {calls.map((call, index) => (
        <ToolCard key={index} call={call} />
      ))}
    </div>
  );
}
