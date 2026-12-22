"use client";

import { FileText, Globe } from "lucide-react";

import { SimilarityBar } from "@/components/shared/similarity-bar";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { SourceRef } from "@/lib/api-client";
import { pageLabel } from "@/lib/pages";
import { cn } from "@/lib/utils";

export function sourceIcon(source: SourceRef) {
  if (source.kind === "web" || source.url) return Globe;
  return FileText;
}

export function sourceLabel(source: SourceRef): string {
  return (
    source.title ??
    source.filename ??
    (source.url ? new URL(source.url).hostname : "Source")
  );
}

export function SourcePages({ source }: { source: SourceRef }) {
  const label = pageLabel(source.page_start, source.page_end);
  if (!label) return null;
  return (
    <span className="shrink-0 whitespace-nowrap text-[10px] font-normal text-subtle">
      {label}
    </span>
  );
}

/** Inline superscript citation chip with hover preview. */
export function CitationChip({
  index,
  source,
  onOpen,
}: {
  index: number;
  source?: SourceRef;
  onOpen?: (source: SourceRef) => void;
}) {
  const chip = (
    <button
      onClick={() => source && onOpen?.(source)}
      aria-label={`Citation ${index}${source ? `: ${sourceLabel(source)}` : ""}`}
      className={cn(
        "mx-0.5 inline-flex h-4 min-w-4 -translate-y-1 items-center justify-center rounded border border-nexus-cyan/30 bg-nexus-cyan/10 px-1 align-middle font-mono text-[10px] leading-none text-nexus-cyan transition-colors",
        source && "hover:border-nexus-cyan/60 hover:bg-nexus-cyan/20",
      )}
    >
      {index}
    </button>
  );

  if (!source) return chip;

  return (
    <Tooltip>
      <TooltipTrigger asChild>{chip}</TooltipTrigger>
      <TooltipContent side="top" className="max-w-xs p-3">
        <p className="mb-1 flex items-center gap-1.5 text-xs font-medium">
          <FileText className="h-3 w-3 text-muted-foreground" />
          {sourceLabel(source)}
          <SourcePages source={source} />
        </p>
        {source.text && (
          <p className="line-clamp-3 text-[11px] leading-relaxed text-muted-foreground">
            {source.text}
          </p>
        )}
        {typeof source.score === "number" && (
          <SimilarityBar score={source.score} className="mt-1.5" />
        )}
      </TooltipContent>
    </Tooltip>
  );
}

/** Numbered source cards rendered under an assistant answer. */
export function SourceCards({
  sources,
  onOpen,
  compact = false,
}: {
  sources: SourceRef[];
  onOpen?: (source: SourceRef) => void;
  compact?: boolean;
}) {
  // Only documents and web links. Sessions saved before memory was removed
  // may still carry "memory" sources; they are not citable.
  const visible = sources.filter((s) => s.kind !== "memory");
  if (visible.length === 0) return null;
  return (
    <div className="mt-3">
      {!compact && (
        <p className="mb-1.5 text-[10px] font-medium uppercase tracking-wider text-subtle">
          Sources
        </p>
      )}
      <div className="flex flex-wrap gap-1.5">
        {visible.map((source, i) => {
          const Icon = sourceIcon(source);
          const index = source.index ?? i + 1;
          return (
            <button
              key={source.chunk_id ?? source.url ?? `${index}-${i}`}
              onClick={() => onOpen?.(source)}
              className="group inline-flex max-w-full items-center gap-1.5 rounded-md border bg-surface px-2 py-1 text-left transition-colors hover:border-nexus-cyan/40"
            >
              <span className="font-mono text-[10px] text-nexus-cyan">
                {index}
              </span>
              <Icon className="h-3 w-3 shrink-0 text-muted-foreground" />
              <span className="max-w-[180px] truncate text-[11px] text-muted-foreground group-hover:text-foreground">
                {sourceLabel(source)}
              </span>
              <SourcePages source={source} />
              {typeof source.score === "number" && (
                <span className="font-mono text-[9px] tabular-nums text-subtle">
                  {Math.round(source.score * 100)}%
                </span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
