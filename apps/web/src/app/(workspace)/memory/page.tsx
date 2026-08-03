"use client";

import { useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Brain, Search, Trash2, Users, X } from "lucide-react";
import { toast } from "sonner";

import { EmptyState } from "@/components/shared/empty-state";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { MemoryCard } from "@/features/memory/components/memory-card";
import { MemoryTimeline } from "@/features/memory/components/memory-timeline";
import { MEMORY_TYPES, type MemoryTypeFilter } from "@/features/memory/lib";
import { api } from "@/lib/api-client";
import type {
  MemoryListResponse,
  MemoryRead,
  MemorySearchResponse,
} from "@/lib/api-types";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import { workspacesApi } from "@/lib/workspaces-api";
import { useWorkspaceStore } from "@/store/workspace-store";

const MemoryStats = dynamic(
  () => import("@/features/memory/components/memory-stats"),
  {
    ssr: false,
    loading: () => <Skeleton className="h-72 w-full" />,
  },
);

export default function MemoryPage() {
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState("");
  const [activeSearch, setActiveSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState<MemoryTypeFilter>("all");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirmTarget, setConfirmTarget] = useState<
    { kind: "one"; memory: MemoryRead } | { kind: "bulk" } | null
  >(null);

  const activeWorkspaceId = useWorkspaceStore((s) => s.activeWorkspaceId);

  const shareSelected = () => {
    if (!activeWorkspaceId) {
      toast.info("Select a workspace on the Team page first");
      return;
    }
    const ids = Array.from(selected);
    void Promise.allSettled(
      ids.map((id) => workspacesApi.shareMemory(id, activeWorkspaceId)),
    ).then((results) => {
      const ok = results.filter((r) => r.status === "fulfilled").length;
      if (ok > 0) toast.success(`Shared ${ok} memor${ok === 1 ? "y" : "ies"} with your team`);
      if (ok < ids.length) toast.error(`${ids.length - ok} failed to share`);
      setSelected(new Set());
      void queryClient.invalidateQueries({
        queryKey: qk.workspaceMemories(activeWorkspaceId),
      });
    });
  };

  const listQuery = useQuery({
    queryKey: qk.memories,
    queryFn: () => api.get<MemoryListResponse>("/api/v1/memories?limit=200"),
    enabled: !activeSearch,
  });

  const searchQuery = useQuery({
    queryKey: qk.memorySearch(activeSearch),
    queryFn: () =>
      api.post<MemorySearchResponse>("/api/v1/memories/search", {
        query: activeSearch,
        top_k: 30,
      }),
    enabled: !!activeSearch,
  });

  const deleteMutation = useMutation({
    mutationFn: async (ids: string[]) => {
      await Promise.all(ids.map((id) => api.delete(`/api/v1/memories/${id}`)));
      return ids.length;
    },
    onSuccess: (count) => {
      queryClient.invalidateQueries({ queryKey: qk.memories });
      queryClient.invalidateQueries({ queryKey: ["memories", "search"] });
      setSelected(new Set());
      setConfirmTarget(null);
      toast.success(count === 1 ? "Memory deleted" : `${count} memories deleted`);
    },
    onError: () => toast.error("Couldn't delete. Try again."),
  });

  const rows: { memory: MemoryRead; score?: number }[] = useMemo(() => {
    const base = activeSearch
      ? (searchQuery.data?.results ?? []).map((r) => ({
          memory: r.memory,
          score: r.score,
        }))
      : (listQuery.data?.items ?? []).map((memory) => ({ memory }));
    return typeFilter === "all"
      ? base
      : base.filter((r) => r.memory.memory_type === typeFilter);
  }, [activeSearch, searchQuery.data, listQuery.data, typeFilter]);

  const allMemories = listQuery.data?.items ?? [];
  const isLoading = activeSearch ? searchQuery.isLoading : listQuery.isLoading;
  const isError = activeSearch ? searchQuery.isError : listQuery.isError;
  const refetchActive = activeSearch ? searchQuery.refetch : listQuery.refetch;

  function toggleSelect(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6">
      <header className="mb-5">
        <h2 className="font-display text-xl font-semibold tracking-tight">
          Memory
        </h2>
        <p className="mt-0.5 text-[13px] text-muted-foreground">
          What Nexus remembers about you — inspect, search, and control it.
        </p>
      </header>

      <Tabs defaultValue="memories">
        <TabsList>
          <TabsTrigger value="memories">Memories</TabsTrigger>
          <TabsTrigger value="timeline">Timeline</TabsTrigger>
          <TabsTrigger value="stats">Stats</TabsTrigger>
        </TabsList>

        <TabsContent value="memories" className="mt-4 space-y-3">
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              setActiveSearch(searchInput.trim());
            }}
          >
            <div className="relative flex-1">
              <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-subtle" />
              <Input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search memories semantically…"
                aria-label="Search memories"
                className="pl-9"
              />
            </div>
            <Button type="submit" variant="secondary">
              Search
            </Button>
            {activeSearch && (
              <Button
                type="button"
                variant="ghost"
                size="icon"
                aria-label="Clear search"
                onClick={() => {
                  setActiveSearch("");
                  setSearchInput("");
                }}
              >
                <X />
              </Button>
            )}
          </form>

          <div className="flex flex-wrap items-center gap-1.5">
            {(["all", ...MEMORY_TYPES] as const).map((type) => (
              <button
                key={type}
                onClick={() => setTypeFilter(type)}
                className={cn(
                  "rounded-full border px-2.5 py-1 text-[11px] font-medium capitalize transition-colors",
                  typeFilter === type
                    ? "border-primary/50 bg-primary/10 text-primary"
                    : "border-border text-muted-foreground hover:text-foreground",
                )}
              >
                {type}
              </button>
            ))}
            {selected.size > 0 && (
              <div className="ml-auto flex items-center gap-1.5">
                <Button
                  variant="outline"
                  size="xs"
                  className="gap-1.5"
                  onClick={() => shareSelected()}
                >
                  <Users />
                  Share {selected.size} to team
                </Button>
                <Button
                  variant="destructive"
                  size="xs"
                  className="gap-1.5"
                  onClick={() => setConfirmTarget({ kind: "bulk" })}
                >
                  <Trash2 />
                  Delete {selected.size}
                </Button>
              </div>
            )}
          </div>

          {isLoading ? (
            <div className="space-y-2" aria-label="Loading memories">
              {Array.from({ length: 5 }, (_, i) => (
                <Skeleton key={i} className="h-20 w-full" />
              ))}
            </div>
          ) : isError ? (
            <EmptyState
              icon={Brain}
              title="Couldn't load memories"
              description="The memory service didn't respond. Check that the backend is running, then retry."
              action={
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void refetchActive()}
                >
                  Retry
                </Button>
              }
            />
          ) : rows.length === 0 ? (
            <EmptyState
              icon={Brain}
              title={activeSearch ? "No matching memories" : "No memories yet"}
              description={
                activeSearch
                  ? "Try a different phrasing — search is semantic, not keyword."
                  : "Chat with Nexus and important facts, preferences, and summaries will be remembered here."
              }
            />
          ) : (
            <div className="space-y-2">
              {rows.map(({ memory, score }) => (
                <MemoryCard
                  key={memory.id}
                  memory={memory}
                  score={score}
                  selected={selected.has(memory.id)}
                  onToggleSelect={toggleSelect}
                  onDelete={(m) => setConfirmTarget({ kind: "one", memory: m })}
                />
              ))}
            </div>
          )}
        </TabsContent>

        <TabsContent value="timeline" className="mt-4">
          {listQuery.isLoading ? (
            <Skeleton className="h-64 w-full" />
          ) : allMemories.length === 0 ? (
            <EmptyState
              icon={Brain}
              title="Nothing on the timeline yet"
              description="Memories appear here grouped by the day they were formed."
            />
          ) : (
            <MemoryTimeline memories={allMemories} />
          )}
        </TabsContent>

        <TabsContent value="stats" className="mt-4">
          {listQuery.isLoading ? (
            <Skeleton className="h-72 w-full" />
          ) : (
            <MemoryStats memories={allMemories} />
          )}
        </TabsContent>
      </Tabs>

      <AlertDialog
        open={!!confirmTarget}
        onOpenChange={(open) => !open && setConfirmTarget(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirmTarget?.kind === "bulk"
                ? `Delete ${selected.size} memories`
                : "Delete memory"}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirmTarget?.kind === "bulk"
                ? "Nexus will permanently forget the selected memories. This can't be undone."
                : `Nexus will permanently forget: “${
                    confirmTarget?.kind === "one"
                      ? confirmTarget.memory.content.slice(0, 120)
                      : ""
                  }”. This can't be undone.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => {
                if (!confirmTarget) return;
                deleteMutation.mutate(
                  confirmTarget.kind === "bulk"
                    ? [...selected]
                    : [confirmTarget.memory.id],
                );
              }}
            >
              {deleteMutation.isPending ? "Deleting…" : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
