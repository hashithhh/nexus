"use client";

import { useMemo } from "react";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { AttributionClaim } from "@/lib/attribution-api";
import { pageLabel } from "@/lib/pages";
import { cn } from "@/lib/utils";

/**
 * The answer with its measured groundedness shown inline.
 *
 * Every sentence carries its verdict: green when a source supports it, amber
 * when no source confirms it, red when a source seems to contradict it. Hovering shows
 * the source text that decided it and its page.
 *
 * Rendered as plain text rather than markdown on purpose. Claim spans are
 * character offsets into the raw answer, and markdown rewrites those offsets;
 * mapping them onto rendered HTML would be guesswork, and a grounding view
 * that highlights the wrong sentence is worse than none. Markdown stays the
 * default view — this is the toggle.
 */

type Band = "strong" | "weak" | "unconfirmed" | "contradicted";

/**
 * Without the entailment model a claim is checked by word overlap, where a
 * score just above the threshold is weak evidence. Show it as such.
 */
const WEAK_SUPPORT_CEILING = 0.55;

function bandFor(claim: AttributionClaim): Band {
  if (claim.verdict === "contradicted") return "contradicted";
  if (claim.verdict === "not_found") return "unconfirmed";
  return claim.checked_by === "lexical" &&
    claim.support_score < WEAK_SUPPORT_CEILING
    ? "weak"
    : "strong";
}

const BAND_STYLES: Record<Band, string> = {
  strong: "decoration-success/50 hover:bg-success/10",
  weak: "decoration-warning/70 hover:bg-warning/10",
  unconfirmed: "decoration-warning decoration-dotted hover:bg-warning/10",
  contradicted: "decoration-destructive decoration-wavy hover:bg-destructive/10",
};

const BAND_LABELS: Record<Band, string> = {
  strong: "Supported",
  weak: "Thin evidence",
  unconfirmed: "Not confirmed",
  contradicted: "Possible conflict",
};

interface Segment {
  text: string;
  claim?: AttributionClaim;
}

/**
 * Slice the answer into claim spans and the prose between them. Claims are
 * sorted and clamped because a malformed span would otherwise silently drop
 * or duplicate answer text — the one failure this view must not have.
 */
function segment(answer: string, claims: AttributionClaim[]): Segment[] {
  // Python records Unicode code points. JavaScript string offsets count UTF-16 units.
  const points = Array.from(answer);
  const ordered = [...claims]
    .filter((c) => c.char_end > c.char_start && c.char_start >= 0)
    .sort((a, b) => a.char_start - b.char_start);

  const segments: Segment[] = [];
  let cursor = 0;

  for (const claim of ordered) {
    const start = Math.max(cursor, Math.min(claim.char_start, points.length));
    const end = Math.max(start, Math.min(claim.char_end, points.length));
    if (start > cursor) segments.push({ text: points.slice(cursor, start).join("") });
    if (end > start) segments.push({ text: points.slice(start, end).join(""), claim });
    cursor = Math.max(cursor, end);
  }
  if (cursor < points.length) segments.push({ text: points.slice(cursor).join("") });

  return segments;
}

function ClaimTooltip({ claim }: { claim: AttributionClaim }) {
  const band = bandFor(claim);
  const top = claim.sources[0];
  const quote = claim.evidence ?? (claim.supported ? top : undefined);
  const pages = pageLabel(quote?.page_start, quote?.page_end);

  return (
    <div className="max-w-xs space-y-1.5">
      <p
        className={cn(
          "text-[12px] font-semibold",
          band === "strong" && "text-success",
          (band === "weak" || band === "unconfirmed") && "text-warning",
          band === "contradicted" && "text-destructive",
        )}
      >
        {BAND_LABELS[band]}
      </p>

      {quote ? (
        <>
          <p className="text-[12px] leading-snug">
            <span className="font-medium">{quote.filename ?? "A source"}</span>
            {pages && `, ${pages}`}
          </p>
          <p className="line-clamp-4 border-l-2 border-border pl-2 text-[11.5px] leading-snug text-muted-foreground">
            {"text" in quote ? quote.text : quote.excerpt}
          </p>
        </>
      ) : (
        <p className="text-[12px] leading-snug text-muted-foreground">
          No source text confirms this sentence. It may be reworded, or it may
          be wrong. Check it before you rely on it.
        </p>
      )}

      {claim.supported && top && (
        <p className="text-[11px] leading-snug text-subtle">
          Without {top.filename ?? "the top source"}, word overlap falls from{" "}
          {claim.support_score.toFixed(2)} to{" "}
          {Math.max(0, claim.support_score - top.necessity).toFixed(2)}.
        </p>
      )}
    </div>
  );
}

export function GroundedAnswer({
  content,
  claims,
}: {
  content: string;
  claims: AttributionClaim[];
}) {
  const segments = useMemo(() => segment(content, claims), [content, claims]);

  return (
    <div className="whitespace-pre-wrap break-words text-[13.5px] leading-relaxed">
      {segments.map((seg, i) =>
        seg.claim ? (
          <Tooltip key={i}>
            <TooltipTrigger asChild>
              <mark
                tabIndex={0}
                className={cn(
                  "cursor-help rounded-sm bg-transparent text-inherit underline decoration-2 underline-offset-4 transition-colors",
                  BAND_STYLES[bandFor(seg.claim)],
                )}
              >
                {seg.text}
              </mark>
            </TooltipTrigger>
            <TooltipContent side="top" className="p-2.5">
              <ClaimTooltip claim={seg.claim} />
            </TooltipContent>
          </Tooltip>
        ) : (
          <span key={i}>{seg.text}</span>
        ),
      )}
    </div>
  );
}
