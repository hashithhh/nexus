"use client";

import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  ChevronDown,
  History,
  ScanSearch,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  attributionApi,
  type Attribution,
  type AttributionClaim,
  type AttributionSource,
} from "@/lib/attribution-api";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/**
 * Measured causation for one answer — distinct from the Sources strip, which
 * only says what was *retrieved*. This says which chunks actually caused which
 * sentence, and flags sentences nothing supported.
 *
 * Attribution is computed off the request path, so it lands seconds after the
 * answer. The panel therefore polls briefly while absent and stays invisible
 * until a measurement exists — an answer with no attribution must look exactly
 * as it did before Phase 6, never like a broken feature.
 */
export function AttributionPanel({ messageId }: { messageId: string }) {
  const [open, setOpen] = useState(false);

  const { data } = useQuery({
    queryKey: qk.attribution(messageId),
    queryFn: () => attributionApi.get(messageId),
    // `null` means "not measured (yet)". Retry on a slow cadence for about a
    // minute, then stop — capture may simply be disabled for this deployment.
    refetchInterval: (query) =>
      query.state.data == null && query.state.dataUpdateCount < 12
        ? 5_000
        : false,
    staleTime: 5 * 60 * 1000,
  });

  if (!data || data.claims.length === 0) return null;

  const ungrounded = data.unsupported_claim_count;

  return (
    <div className="mt-2.5">
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[11px] text-subtle transition-colors hover:bg-accent/50 hover:text-muted-foreground"
      >
        <ScanSearch className="h-3 w-3" />
        Why this answer
        {ungrounded > 0 && (
          <Badge variant="warning" className="ml-0.5">
            <AlertTriangle className="h-2.5 w-2.5" />
            {ungrounded} unsupported
          </Badge>
        )}
        <ChevronDown
          className={cn(
            "h-3 w-3 transition-transform duration-200",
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
            <ClaimList attribution={data} />
            <ReplayView messageId={messageId} />
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

/**
 * "Would this answer see the same sources today?" — re-ranks the stored
 * evidence under whatever the ranker has learned since the turn ran.
 *
 * On demand rather than automatic: it is a diagnostic, and running it for
 * every visible message would be noise.
 */
function ReplayView({ messageId }: { messageId: string }) {
  const {
    mutate,
    data: replay,
    isPending,
    isError,
  } = useMutation({
    mutationFn: () => attributionApi.replay(messageId),
  });

  if (!replay) {
    return (
      <div className="mt-2 pl-3">
        <button
          onClick={() => mutate()}
          disabled={isPending}
          className="inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-[11px] text-muted-foreground transition-colors hover:bg-accent/50 disabled:opacity-50"
        >
          <History className="h-3 w-3" />
          {isPending ? "Replaying…" : "Replay ranking"}
        </button>
        {isError && (
          <p className="mt-1 text-[11px] text-destructive">
            Replay failed. Try again.
          </p>
        )}
      </div>
    );
  }

  if (!replay.applied) {
    return (
      <p className="mt-2 pl-3 text-[11px] text-subtle">
        Nothing has been trained yet, so ranking would be unchanged.
      </p>
    );
  }

  const moved = replay.entries.filter((e) => e.rank_delta !== 0);

  return (
    <div className="mt-2 space-y-1.5 pl-3">
      <p className="text-[11px] text-muted-foreground">
        Under weights v{replay.weights_version}:{" "}
        {replay.improvement > 0 ? (
          <span className="text-success">
            +{replay.improvement} causal source
            {replay.improvement === 1 ? "" : "s"} into the top {replay.top_k}
          </span>
        ) : replay.improvement < 0 ? (
          <span className="text-warning">
            {replay.improvement} causal source
            {replay.improvement === -1 ? "" : "s"} lost from the top{" "}
            {replay.top_k}
          </span>
        ) : (
          <span>same causal sources in the top {replay.top_k}</span>
        )}
      </p>

      {moved.length === 0 ? (
        <p className="text-[11px] text-subtle">Order unchanged.</p>
      ) : (
        <ul className="space-y-0.5">
          {moved.map((entry) => (
            <li
              key={entry.retrieval_id}
              className="flex items-center gap-1.5 text-[11px]"
            >
              {entry.rank_delta > 0 ? (
                <ArrowUp className="h-3 w-3 shrink-0 text-success" />
              ) : (
                <ArrowDown className="h-3 w-3 shrink-0 text-warning" />
              )}
              <span className="max-w-[180px] truncate text-muted-foreground">
                {entry.filename ?? "Source"}
              </span>
              <span className="font-mono text-[10px] tabular-nums text-subtle">
                #{entry.original_rank + 1} → #{entry.replayed_rank + 1}
              </span>
              {entry.contributed && (
                <Badge variant="primary" className="ml-0.5">
                  causal
                </Badge>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ClaimList({ attribution }: { attribution: Attribution }) {
  return (
    <ul className="mt-1.5 space-y-2 border-l-2 border-nexus-cyan/30 pl-3">
      {attribution.claims.map((claim) => (
        <ClaimRow key={claim.claim_index} claim={claim} />
      ))}
    </ul>
  );
}

function ClaimRow({ claim }: { claim: AttributionClaim }) {
  return (
    <li>
      <p
        className={cn(
          "text-[12px] leading-relaxed",
          claim.supported ? "text-muted-foreground" : "text-warning",
        )}
      >
        {claim.text}
      </p>

      {claim.supported ? (
        <div className="mt-1 flex flex-wrap gap-1.5">
          {claim.sources.map((source) => (
            <SourceChip key={source.retrieval_id} source={source} />
          ))}
        </div>
      ) : (
        <p className="mt-0.5 flex items-center gap-1 text-[11px] text-warning/80">
          <AlertTriangle className="h-3 w-3 shrink-0" />
          No retrieved source supports this sentence.
        </p>
      )}
    </li>
  );
}

/** One causal source, with the measurement behind it on hover. */
function SourceChip({ source }: { source: AttributionSource }) {
  const pct = Math.round(Math.max(0, Math.min(1, source.causal_score)) * 100);

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span className="inline-flex max-w-full items-center gap-1.5 rounded-md border bg-surface px-2 py-1">
          <span className="max-w-[160px] truncate text-[11px] text-muted-foreground">
            {source.filename ?? "Source"}
          </span>
          <span className="font-mono text-[9px] tabular-nums text-nexus-cyan">
            {pct}%
          </span>
        </span>
      </TooltipTrigger>
      <TooltipContent side="top" className="max-w-xs p-3">
        <p className="mb-1 text-xs font-medium">{source.filename ?? "Source"}</p>
        <p className="line-clamp-3 text-[11px] leading-relaxed text-muted-foreground">
          {source.excerpt}
        </p>
        <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-0.5 font-mono text-[10px] tabular-nums text-subtle">
          <dt>necessity</dt>
          <dd className="text-right">{source.necessity.toFixed(2)}</dd>
          <dt>sufficiency</dt>
          <dd className="text-right">{source.sufficiency.toFixed(2)}</dd>
        </dl>
        <p className="mt-1.5 text-[10px] leading-snug text-subtle">
          Necessity: support lost without it. Sufficiency: support it gives
          alone.
        </p>
      </TooltipContent>
    </Tooltip>
  );
}
