import type { MemoryRead } from "@/lib/api-types";

export const MEMORY_TYPES = [
  "fact",
  "preference",
  "summary",
  "interaction",
] as const;

export type MemoryTypeFilter = (typeof MEMORY_TYPES)[number] | "all";

export const TYPE_STYLES: Record<string, string> = {
  fact: "bg-info/10 text-info",
  preference: "bg-primary/15 text-primary",
  summary: "bg-warning/15 text-warning",
  interaction: "bg-secondary text-secondary-foreground",
};

export function importanceOf(memory: MemoryRead): number | null {
  const value = memory.memory_metadata?.["importance"];
  return typeof value === "number" ? value : null;
}

export function tagsOf(memory: MemoryRead): string[] {
  const value = memory.memory_metadata?.["tags"];
  return Array.isArray(value)
    ? value.filter((t): t is string => typeof t === "string")
    : [];
}
