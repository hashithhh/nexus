"use client";

import { format, isToday, isYesterday, startOfDay } from "date-fns";

import { Badge } from "@/components/ui/badge";
import { TYPE_STYLES } from "@/features/memory/lib";
import type { MemoryRead } from "@/lib/api-types";
import { cn } from "@/lib/utils";

function dayLabel(date: Date): string {
  if (isToday(date)) return "Today";
  if (isYesterday(date)) return "Yesterday";
  return format(date, "MMMM d, yyyy");
}

export function MemoryTimeline({ memories }: { memories: MemoryRead[] }) {
  const groups = new Map<number, MemoryRead[]>();
  for (const memory of memories) {
    const day = startOfDay(new Date(memory.created_at)).getTime();
    const list = groups.get(day) ?? [];
    list.push(memory);
    groups.set(day, list);
  }
  const sortedDays = [...groups.entries()].sort(([a], [b]) => b - a);

  return (
    <div className="relative space-y-6 pl-5">
      <div
        aria-hidden
        className="absolute bottom-1 left-[5px] top-1 w-px bg-border"
      />
      {sortedDays.map(([day, items]) => (
        <section key={day} aria-label={dayLabel(new Date(day))}>
          <div className="relative mb-2.5 flex items-center gap-2.5">
            <span
              aria-hidden
              className="absolute -left-[19px] h-2.5 w-2.5 rounded-full border-2 border-background bg-gradient-violet"
            />
            <h3 className="font-display text-[13px] font-medium">
              {dayLabel(new Date(day))}
            </h3>
            <span className="text-[11px] text-subtle">
              {items.length} {items.length === 1 ? "memory" : "memories"}
            </span>
          </div>
          <div className="space-y-2">
            {items
              .sort(
                (a, b) =>
                  new Date(b.created_at).getTime() -
                  new Date(a.created_at).getTime(),
              )
              .map((memory) => (
                <div
                  key={memory.id}
                  className="rounded-lg border bg-surface/60 px-3.5 py-2.5"
                >
                  <p className="text-[13px] leading-relaxed text-foreground/90">
                    {memory.content}
                  </p>
                  <div className="mt-1.5 flex items-center gap-2">
                    <Badge
                      className={cn(
                        "border-transparent",
                        TYPE_STYLES[memory.memory_type] ??
                          TYPE_STYLES.interaction,
                      )}
                    >
                      {memory.memory_type}
                    </Badge>
                    <span className="text-[11px] text-subtle">
                      {format(new Date(memory.created_at), "h:mm a")}
                    </span>
                  </div>
                </div>
              ))}
          </div>
        </section>
      ))}
    </div>
  );
}
