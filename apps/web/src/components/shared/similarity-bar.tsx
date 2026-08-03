import { cn } from "@/lib/utils";

/** Cyan similarity meter with a mono percentage — the RAG/data accent. */
export function SimilarityBar({
  score,
  className,
}: {
  /** 0..1 */
  score: number;
  className?: string;
}) {
  const pct = Math.round(Math.max(0, Math.min(1, score)) * 100);
  return (
    <div className={cn("flex items-center gap-2", className)}>
      <div
        role="meter"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label="Similarity"
        className="h-1 w-16 overflow-hidden rounded-full bg-muted"
      >
        <div
          className="h-full rounded-full bg-nexus-cyan/80"
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="font-mono text-[10px] tabular-nums text-nexus-cyan">
        {pct}%
      </span>
    </div>
  );
}
