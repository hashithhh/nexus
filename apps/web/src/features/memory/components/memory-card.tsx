"use client";

import { memo } from "react";
import { formatDistanceToNow } from "date-fns";
import { Trash2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { SimilarityBar } from "@/components/shared/similarity-bar";
import { importanceOf, tagsOf, TYPE_STYLES } from "@/features/memory/lib";
import type { MemoryRead } from "@/lib/api-types";
import { cn } from "@/lib/utils";

function ImportanceDots({ value }: { value: number }) {
  const filled = Math.round(Math.max(0, Math.min(1, value)) * 5);
  return (
    <div
      className="flex items-center gap-0.5"
      aria-label={`Importance ${filled} of 5`}
      role="meter"
      aria-valuenow={filled}
      aria-valuemin={0}
      aria-valuemax={5}
    >
      {Array.from({ length: 5 }, (_, i) => (
        <span
          key={i}
          className={cn(
            "h-1.5 w-1.5 rounded-full",
            i < filled ? "bg-nexus-violet" : "bg-muted",
          )}
        />
      ))}
    </div>
  );
}

interface MemoryCardProps {
  memory: MemoryRead;
  score?: number;
  selected: boolean;
  onToggleSelect: (id: string) => void;
  onDelete: (memory: MemoryRead) => void;
}

function MemoryCardImpl({
  memory,
  score,
  selected,
  onToggleSelect,
  onDelete,
}: MemoryCardProps) {
  const importance = importanceOf(memory);
  const tags = tagsOf(memory);

  return (
    <div
      className={cn(
        "group rounded-lg border bg-surface p-3.5 transition-colors",
        selected ? "border-primary/50 bg-primary/5" : "hover:border-border",
      )}
    >
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggleSelect(memory.id)}
          aria-label="Select memory"
          className="mt-1 h-3.5 w-3.5 shrink-0 cursor-pointer appearance-none rounded border border-border bg-transparent transition-colors checked:border-primary checked:bg-primary"
        />
        <div className="min-w-0 flex-1">
          <p className="text-[13px] leading-relaxed text-foreground/95">
            {memory.content}
          </p>
          <div className="mt-2.5 flex flex-wrap items-center gap-2">
            <Badge
              className={cn(
                "border-transparent",
                TYPE_STYLES[memory.memory_type] ?? TYPE_STYLES.interaction,
              )}
            >
              {memory.memory_type}
            </Badge>
            {importance !== null && <ImportanceDots value={importance} />}
            {typeof score === "number" && <SimilarityBar score={score} />}
            {tags.slice(0, 4).map((tag) => (
              <span key={tag} className="text-[11px] text-subtle">
                #{tag}
              </span>
            ))}
            <span className="ml-auto text-[11px] text-subtle">
              {formatDistanceToNow(new Date(memory.created_at), {
                addSuffix: true,
              })}
            </span>
          </div>
        </div>
        <Button
          variant="ghost"
          size="icon-xs"
          aria-label="Delete memory"
          className="opacity-0 transition-opacity hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100"
          onClick={() => onDelete(memory)}
        >
          <Trash2 />
        </Button>
      </div>
    </div>
  );
}

export const MemoryCard = memo(
  MemoryCardImpl,
  (prev, next) =>
    prev.memory.id === next.memory.id &&
    prev.memory.content === next.memory.content &&
    prev.selected === next.selected &&
    prev.score === next.score,
);
