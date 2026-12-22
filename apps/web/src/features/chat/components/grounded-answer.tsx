"use client";

import { useMemo } from "react";

import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { AttributionClaim } from "@/lib/attribution-api";
import { cn } from "@/lib/utils";

/**
 * The answer with its measured groundedness shown inline.
 *
 * The attribution panel already held all of this, one click away, and nobody
 * clicks. Here every sentence carries its own support: solid where the
 * evidence is strong, amber where it is thin, red where nothing retrieved
 * backs it at all. Hovering a sentence names the chunk that *caused* it and
 * what removing that chunk would cost — the counterfactual, in words.
 *
 * Rendered as plain text rather than markdown on purpose. Claim spans are
 * character offsets into the raw answer, and markdown rewrites those offsets;
 * mapping them onto rendered HTML would be guesswork, and a grounding view
 * that highlights the wrong sentence is worse than none. Markdown stays the
 * default view — this is the toggle.
 */

type Band = "strong" | "weak" | "unsupported";

/**
 * Thresholds mirror the backend's meaning rather than inventing new ones:
 * `supported` already encodes `attribution_support_threshold`, so this only
 * needs to split the supported range into confident and marginal.
 */
const WEAK_SUPPORT_CEILING = 0.55;

function bandFor(claim: AttributionClaim): Band {
  if (!claim.supported) return "unsupported";
  return claim.support_score < WEAK_SUPPORT_CEILING ? "weak" : "strong";
}

const BAND_STYLES: Record<Band, string> = {
  strong: "decoration-success/50 hover:bg-success/10",
  weak: "decoration-warning/70 hover:bg-warning/10",
  unsupported:
    "decoration-destructive decoration-dotted hover:bg-destructive/10",
};

const BAND_LABELS: Record<Band, string> = {
  strong: "Grounded",
  weak: "Thin evidence",
  unsupported: "Unsupported",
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

  return (
    <div className="max-w-xs space-y-1.5">
      <div className="flex items-center gap-2">
        <span
          className={cn(
            "text-[11px] font-semibold uppercase tracking-wider",
            band === "strong" && "text-success",
            band === "weak" && "text-warning",
            band === "unsupported" && "text-destructive",
          )}
        >
          {BAND_LABELS[band]}
        </span>
        <span className="font-mono text-[11px] text-subtle">
          support {claim.support_score.toFixed(2)}
        </span>
      </div>

      {top ? (
        <>
          <p className="text-[12px] leading-snug">
            Strongest supporting source{" "}
            <span className="font-medium">{top.filename ?? "a source"}</span>.
          </p>
          {/* The counterfactual stated plainly — this is the whole product. */}
          <p className="text-[11.5px] leading-snug text-muted-foreground">
            Removing it would drop this sentence&rsquo;s support from{" "}
            <span className="font-mono">{claim.support_score.toFixed(2)}</span>{" "}
            to{" "}
            <span className="font-mono">
              {Math.max(0, claim.support_score - top.necessity).toFixed(2)}
            </span>
            .
          </p>
          <p className="line-clamp-3 border-l-2 border-border pl-2 text-[11.5px] italic leading-snug text-subtle">
            {top.excerpt}
          </p>
        </>
      ) : (
        <p className="text-[12px] leading-snug text-muted-foreground">
          No retrieved source measurably supports this sentence. Treat it as the
          model&rsquo;s own assertion.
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
