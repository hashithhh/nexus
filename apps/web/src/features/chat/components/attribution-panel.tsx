"use client";

import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  CircleHelp,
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
import { pageLabel } from "@/lib/pages";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";

/**
 * The check behind one answer — distinct from the Sources strip, which only
 * says what was *retrieved*. Each sentence is supported, contradicted or not
 * confirmed, with the source text that decided it.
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

  const contradicted = data.contradicted_claim_count;
  const unconfirmed = data.unsupported_claim_count - contradicted;

  return (
    <div className="mt-2.5">
      <button
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="inline-flex items-center gap-1.5 rounded-md px-1.5 py-1 text-[11px] text-subtle transition-colors hover:bg-accent/50 hover:text-muted-foreground"
      >
        <ScanSearch className="h-3 w-3" />
        Check this answer
        {contradicted > 0 && (
          <Badge variant="destructive" className="ml-0.5">
            <AlertTriangle className="h-2.5 w-2.5" />
            {contradicted} possible{" "}
            {contradicted === 1 ? "conflict" : "conflicts"}
          </Badge>
        )}
        {unconfirmed > 0 && (
          <Badge variant="warning" className="ml-0.5">
            <CircleHelp className="h-2.5 w-2.5" />
            {unconfirmed} not confirmed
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

const VERDICTS = {
  supported: {
    icon: Check,
    label: "Supported by",
    className: "text-success",
  },
  contradicted: {
    icon: AlertTriangle,
    label: "Possible conflict with",
    className: "text-destructive",
  },
  not_found: {
    icon: CircleHelp,
    label: "Not confirmed. Check the sources before you rely on this.",
    className: "text-warning",
  },
} as const;

function ClaimRow({ claim }: { claim: AttributionClaim }) {
  const verdict = VERDICTS[claim.verdict];
  const Icon = verdict.icon;
  const evidence = claim.evidence;
  const pages = pageLabel(evidence?.page_start, evidence?.page_end);

  return (
    <li>
      <p className="text-[12px] leading-relaxed text-foreground/90">
        {claim.text}
      </p>
      {(evidence || claim.verdict !== "supported") && (
        <p
          className={cn(
            "mt-0.5 flex items-center gap-1 text-[11px]",
            verdict.className,
          )}
        >
          <Icon className="h-3 w-3 shrink-0" />
          <span className="min-w-0 truncate">
            {verdict.label}
            {evidence && ` ${evidence.filename ?? "a source"}`}
            {pages && `, ${pages}`}
          </span>
        </p>
      )}
      {evidence && (
        <blockquote className="mt-1 border-l-2 border-border pl-2 text-[11.5px] leading-relaxed text-muted-foreground">
          {evidence.text}
        </blockquote>
      )}
      {claim.verdict === "supported" && claim.sources.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          {claim.sources.map((source) => (
            <SourceChip key={source.retrieval_id} source={source} />
          ))}
        </div>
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
