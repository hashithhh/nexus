"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, ChevronDown, ScanSearch } from "lucide-react";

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
 * Attribution is measured off the request path by a background job, so it can
 * land seconds or, behind a queue backlog or workers scaling up from zero,
 * minutes after the answer. The panel polls the cheap status endpoint with
 * backoff, fetches the measurement once it completes, and offers a manual
 * check after POLL_WINDOW. A turn with no measurement ("none": capture
 * disabled, or nothing was retrieved) renders nothing, as it did before
 * attribution existed.
 */
const POLL_WINDOW = 10 * 60_000;

export function AttributionPanel({ messageId }: { messageId: string }) {
  const [open, setOpen] = useState(false);
  const [expired, setExpired] = useState(false);
  const statusQuery = useQuery({
    queryKey: [...qk.attribution(messageId), "status"],
    queryFn: () => attributionApi.status(messageId),
    enabled: !expired,
    refetchInterval: ({ state }) => {
      const status = state.data?.status;
      // Capture commits asynchronously and can race the first status read.
      if (status === "none" && state.dataUpdateCount <= 2) return 2_000;
      if (status !== "pending" && status !== "running") return false;
      return Math.min(2_000 * 2 ** (state.dataUpdateCount - 1), 30_000);
    },
  });
  const status = statusQuery.data?.status;
  const waiting = status === "pending" || status === "running";

  useEffect(() => {
    if (!waiting || expired) return;
    const timer = window.setTimeout(() => setExpired(true), POLL_WINDOW);
    return () => window.clearTimeout(timer);
  }, [waiting, expired]);

  const { data } = useQuery({
    queryKey: qk.attribution(messageId),
    queryFn: () => attributionApi.get(messageId),
    enabled: status === "completed",
    staleTime: 5 * 60 * 1000,
  });

  if (status === "failed") {
    return <p className="mt-2 text-xs text-subtle">Measurement failed</p>;
  }
  if (waiting) {
    return (
      <div className="mt-2 text-xs text-subtle">
        {expired ? (
          <button
            className="underline"
            onClick={() => {
              setExpired(false);
              void statusQuery.refetch();
            }}
          >
            Check again
          </button>
        ) : (
          <span role="status">Measuring evidence…</span>
        )}
      </div>
    );
  }
  if (status !== "completed" || !data || data.claims.length === 0) return null;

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
          </motion.div>
        )}
      </AnimatePresence>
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
        <p className="mb-1 text-xs font-medium">
          {source.filename ?? "Source"}
        </p>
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
