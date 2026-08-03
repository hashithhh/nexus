"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Brain,
  Library,
  MessageSquare,
  Network,
  Plus,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { documentRegistry } from "@/features/knowledge/registry";
import { api } from "@/lib/api-client";
import type { MemoryListResponse } from "@/lib/api-types";
import { qk } from "@/lib/query-keys";
import { sessionRepo } from "@/lib/sessions";
import { useAgentsStore } from "@/store/agents-store";
import { useAuthStore } from "@/store/auth-store";
import { cn } from "@/lib/utils";

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Working late";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function StatCard({
  label,
  value,
  icon: Icon,
  href,
  loading,
}: {
  label: string;
  value: string | number;
  icon: React.ComponentType<{ className?: string }>;
  href: string;
  loading?: boolean;
}) {
  return (
    <Link
      href={href}
      className="group rounded-lg border bg-surface p-4 transition-colors hover:border-primary/40"
    >
      <div className="flex items-center justify-between">
        <p className="text-[11px] font-medium uppercase tracking-wider text-subtle">
          {label}
        </p>
        <Icon className="h-4 w-4 text-muted-foreground transition-colors group-hover:text-primary" />
      </div>
      {loading ? (
        <Skeleton className="mt-2 h-7 w-14" />
      ) : (
        <p className="mt-1 font-display text-2xl font-semibold tabular-nums">
          {value}
        </p>
      )}
    </Link>
  );
}

export default function DashboardPage() {
  const user = useAuthStore((s) => s.user);
  const runs = useAgentsStore((s) => s.runs);

  const sessionsQuery = useQuery({
    queryKey: qk.sessions,
    queryFn: () => sessionRepo.list(),
  });
  const memoriesQuery = useQuery({
    queryKey: qk.memories,
    queryFn: () => api.get<MemoryListResponse>("/api/v1/memories?limit=200"),
  });
  const documentsQuery = useQuery({
    queryKey: qk.documents,
    queryFn: () => documentRegistry.list(),
  });

  const healthQuery = useQuery({
    queryKey: qk.health,
    queryFn: async () => {
      const start = performance.now();
      await api.get("/health");
      return { ok: true, latencyMs: Math.round(performance.now() - start) };
    },
    refetchInterval: 30_000,
    retry: 0,
  });

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6">
      <header className="mb-6 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="font-display text-2xl font-semibold tracking-tight">
            {greeting()}
            {user?.full_name ? `, ${user.full_name.split(" ")[0]}` : ""}.
          </h2>
          <p className="mt-1 text-[13px] text-muted-foreground">
            How can Nexus help accelerate your research today?
          </p>
        </div>
        <Button variant="gradient" size="sm" asChild>
          <Link href="/chat">
            <Plus />
            New chat
          </Link>
        </Button>
      </header>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Conversations"
          value={sessionsQuery.data?.length ?? 0}
          icon={MessageSquare}
          href="/chat"
          loading={sessionsQuery.isLoading}
        />
        <StatCard
          label="Memories"
          value={memoriesQuery.data?.total ?? 0}
          icon={Brain}
          href="/memory"
          loading={memoriesQuery.isLoading}
        />
        <StatCard
          label="Documents"
          value={documentsQuery.data?.length ?? 0}
          icon={Library}
          href="/knowledge"
          loading={documentsQuery.isLoading}
        />
        <StatCard
          label="Agent runs"
          value={runs.length}
          icon={Network}
          href="/agents"
        />
      </div>

      <div className="mt-3 grid gap-3 lg:grid-cols-3">
        <div className="rounded-lg border bg-surface p-4 lg:col-span-2">
          <div className="mb-3 flex items-center justify-between">
            <p className="text-[11px] font-medium uppercase tracking-wider text-subtle">
              Recent conversations
            </p>
            <Link
              href="/chat"
              className="text-[11px] text-primary hover:underline"
            >
              View all
            </Link>
          </div>
          {sessionsQuery.isLoading ? (
            <div className="space-y-2">
              {Array.from({ length: 3 }, (_, i) => (
                <Skeleton key={i} className="h-9 w-full" />
              ))}
            </div>
          ) : (sessionsQuery.data ?? []).length === 0 ? (
            <p className="py-6 text-center text-[13px] text-subtle">
              No conversations yet — start your first chat.
            </p>
          ) : (
            <ul className="divide-y divide-border/60">
              {(sessionsQuery.data ?? []).slice(0, 6).map((session) => (
                <li key={session.id}>
                  <Link
                    href={`/chat/${session.id}`}
                    className="flex items-center gap-3 py-2 text-[13px] text-muted-foreground transition-colors hover:text-foreground"
                  >
                    <MessageSquare className="h-3.5 w-3.5 shrink-0 text-subtle" />
                    <span className="min-w-0 flex-1 truncate">
                      {session.title}
                    </span>
                    <span className="text-[11px] text-subtle">
                      {session.messages.length} messages
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border bg-surface p-4">
          <p className="mb-3 text-[11px] font-medium uppercase tracking-wider text-subtle">
            System status
          </p>
          <div className="flex items-center gap-2.5">
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                healthQuery.isLoading
                  ? "animate-pulse bg-muted-foreground"
                  : healthQuery.data?.ok
                    ? "bg-success"
                    : "bg-destructive",
              )}
              aria-hidden
            />
            <span className="text-[13px]">
              {healthQuery.isLoading
                ? "Checking…"
                : healthQuery.data?.ok
                  ? "API operational"
                  : "API unreachable"}
            </span>
            {healthQuery.data?.ok && (
              <Badge variant="info" className="ml-auto font-mono">
                {healthQuery.data.latencyMs}ms
              </Badge>
            )}
          </div>
          <div className="mt-3 flex items-center gap-2 border-t pt-3 text-[11px] text-subtle">
            <Activity className="h-3.5 w-3.5" />
            Checked every 30 seconds from this device
          </div>
        </div>
      </div>
    </div>
  );
}
