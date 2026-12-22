"use client";

import { JobHistory } from "./job-history";
import { useRef, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpFromLine,
  CheckCircle2,
  CircleAlert,
  Clock3,
  FileText,
  Layers3,
  RefreshCw,
} from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { api } from "@/lib/api-client";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/store/auth-store";

type Usage = {
  turns: number;
  completed: number;
  failed: number;
  calls: number;
  tokens: number;
  mean_ms: number | null;
};
type Job = {
  id: string;
  kind: "ingest" | "attribution";
  state: "queued" | "running" | "completed" | "dead" | "cancelled";
  attempts: number;
  created_at: string;
  updated_at: string;
};
const statuses = {
  queued: "Queued",
  running: "Processing",
  completed: "Completed",
  dead: "Needs attention",
  cancelled: "Cancelled",
};
const active = (job: Job) => job.state === "queued" || job.state === "running";

export default function ActivityPage() {
  const owner = useAuthStore((s) => s.user?.id);
  const client = useQueryClient();
  const [expanded, setExpanded] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement>(null);
  const [failedUpload, setFailedUpload] = useState<{
    file: File;
    key: string;
  } | null>(null);
  const [filter, setFilter] = useState<"All" | "Active" | "Failed">("All");
  const usage = useQuery({
    queryKey: ["activity", owner],
    queryFn: () => api.get<Usage>("/api/v1/agents/activity"),
    enabled: !!owner,
    refetchOnMount: "always",
    refetchInterval: 30000,
  });
  const jobs = useQuery({
    queryKey: ["jobs", owner],
    enabled: !!owner,
    refetchOnMount: "always",
    queryFn: async () => {
      const next = await api.get<Job[]>("/api/v1/jobs");
      const prev = client.getQueryData<Job[]>(["jobs", owner]);
      if (
        next.some(
          (j) =>
            j.kind === "ingest" &&
            j.state === "completed" &&
            !prev?.some((p) => p.id === j.id && p.state === "completed"),
        )
      ) {
        void client.invalidateQueries({ queryKey: qk.documents });
      }
      return next;
    },
    refetchInterval: (query) => (query.state.data?.some(active) ? 2500 : 30000),
  });
  const action = useMutation({
    mutationFn: async (
      operation:
        { file: File; key: string } | { id: string; type: "cancel" | "retry" },
    ) => {
      if ("file" in operation) {
        const form = new FormData();
        form.append("file", operation.file);
        return api.post<Job>("/api/v1/jobs/ingest", form, {
          headers: { "Idempotency-Key": operation.key },
        });
      }
      return api.post<Job>(`/api/v1/jobs/${operation.id}/${operation.type}`);
    },
    onSuccess: (_, op) => {
      if ("file" in op) {
        setFailedUpload(null);
        setFilter("All");
        toast.success("Upload queued");
      }
      void jobs.refetch();
    },
    onError: (e, op) => {
      if ("file" in op) setFailedUpload(op);
      toast.error(e.message);
    },
  });
  const today = usage.data;
  const rows = jobs.data?.filter(
    (j) =>
      filter === "All" ||
      (filter === "Active" ? active(j) : j.state === "dead"),
  );
  const cards = today && [
    [
      "Research turns",
      today.turns.toLocaleString(),
      `${today.completed} completed · ${today.failed} failed`,
    ],
    [
      "Reported tokens",
      today.tokens.toLocaleString(),
      `${today.calls} model attempts`,
    ],
    [
      "Mean duration",
      today.mean_ms == null ? "—" : `${(today.mean_ms / 1000).toFixed(2)} s`,
      "Completed turns",
    ],
    [
      "Success rate",
      today.turns
        ? `${Math.round((100 * today.completed) / today.turns)}%`
        : "—",
      "Completed of all turns",
    ],
  ];
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-6xl space-y-8 px-4 py-7 sm:px-8 sm:py-10">
        <header className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">
              Your activity
            </h1>
            <p className="mt-1 text-sm text-muted-foreground">
              Today’s usage since midnight UTC
            </p>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              void usage.refetch();
              void jobs.refetch();
            }}
          >
            <RefreshCw
              className={cn(
                "h-4 w-4",
                (usage.isFetching || jobs.isFetching) && "animate-spin",
              )}
            />{" "}
            Refresh
          </Button>
        </header>
        {usage.isError && (
          <p role="alert">Couldn’t refresh your usage. Try again.</p>
        )}
        {usage.isPending && <p role="status">Loading usage…</p>}
        {cards && (
          <dl className="grid grid-cols-2 overflow-hidden rounded-2xl border bg-gradient-to-br from-primary/10 via-card to-card lg:grid-cols-4">
            {cards.map(([title, value, caption]) => (
              <div
                key={title}
                className="border-b border-r p-4 even:border-r-0 last:border-b-0 sm:p-6 lg:border-b-0 lg:even:border-r lg:last:border-r-0"
              >
                <dt className="text-xs font-medium text-muted-foreground">
                  {title}
                </dt>
                <dd className="my-2 text-xl font-semibold tracking-tight tabular-nums sm:text-3xl">
                  {value}
                </dd>
                <dd className="text-xs text-muted-foreground">{caption}</dd>
              </div>
            ))}
          </dl>
        )}
        <section className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold tracking-tight">
                Background jobs
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">
                Latest 50 jobs · Uploads up to 16 MiB
              </p>
            </div>
            <input
              hidden
              ref={picker}
              type="file"
              aria-label="Background document"
              accept=".pdf,.txt,.md,.markdown"
              onChange={(e) => {
                const file = e.target.files?.[0];
                e.target.value = "";
                if (!file) return;
                if (file.size > 16 * 1024 * 1024)
                  return void toast.error("Choose a file up to 16 MiB.");
                action.mutate({ file, key: crypto.randomUUID() });
              }}
            />
            <Button
              disabled={action.isPending}
              onClick={() => picker.current?.click()}
            >
              <ArrowUpFromLine className="h-4 w-4" />
              Queue upload
            </Button>
          </div>
          {failedUpload && (
            <Button
              variant="outline"
              disabled={action.isPending}
              onClick={() => action.mutate(failedUpload)}
            >
              Retry upload
            </Button>
          )}
          <div className="inline-flex gap-1 rounded-lg bg-muted/60 p-1">
            {(["All", "Active", "Failed"] as const).map((f) => (
              <button
                key={f}
                onClick={() => setFilter(f)}
                aria-pressed={filter === f}
                className={cn(
                  "rounded-md px-3 py-1 text-sm",
                  filter === f
                    ? "bg-background shadow-sm"
                    : "text-muted-foreground",
                )}
              >
                {f}
              </button>
            ))}
          </div>
          {jobs.isError && (
            <p role="alert">Couldn’t refresh jobs. Try again.</p>
          )}
          {jobs.isPending && <p role="status">Loading jobs…</p>}
          {rows && !rows.length && (
            <p className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
              {filter === "All"
                ? "Queue a file or ask a question to see work here."
                : "No jobs match this filter."}
            </p>
          )}
          {!!rows?.length && (
            <ul className="divide-y rounded-xl border bg-card">
              {rows.map((j) => {
                const Icon = j.kind === "ingest" ? FileText : Layers3;
                const Status =
                  j.state === "completed"
                    ? CheckCircle2
                    : j.state === "dead"
                      ? CircleAlert
                      : Clock3;
                return (
                  <li
                    key={j.id}
                    className="flex flex-wrap items-center gap-3 px-4 py-4"
                  >
                    <span className="rounded-lg bg-primary/10 p-2 text-primary">
                      <Icon size={18} />
                    </span>
                    <div className="mr-auto min-w-[145px]">
                      <p className="text-sm font-medium">
                        {j.kind === "ingest"
                          ? "Document upload"
                          : "Evidence analysis"}
                      </p>
                      <p className="mt-1 text-xs text-muted-foreground">
                        {new Date(j.created_at).toLocaleString()} · {j.attempts}{" "}
                        {j.attempts === 1 ? "attempt" : "attempts"}
                      </p>
                    </div>
                    <span
                      className={cn(
                        "inline-flex items-center gap-1.5 text-xs font-medium",
                        j.state === "dead"
                          ? "text-destructive"
                          : j.state === "completed"
                            ? "text-emerald-600 dark:text-emerald-400"
                            : "text-muted-foreground",
                      )}
                    >
                      <Status size={14} />
                      {statuses[j.state]}
                    </span>
                    <Button
                      size="sm"
                      variant="outline"
                      aria-expanded={expanded === j.id}
                      onClick={() =>
                        setExpanded(expanded === j.id ? null : j.id)
                      }
                    >
                      {expanded === j.id ? "Hide history" : "View history"}
                    </Button>
                    {j.kind === "ingest" && j.state === "completed" && (
                      <Link
                        href="/knowledge"
                        className="text-xs text-primary hover:underline"
                      >
                        Open library
                      </Link>
                    )}
                    {j.state === "dead" && (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={action.isPending}
                        onClick={() =>
                          action.mutate({ id: j.id, type: "retry" })
                        }
                      >
                        Retry
                      </Button>
                    )}
                    {(active(j) || j.state === "dead") && (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={action.isPending}
                        onClick={() => {
                          if (
                            window.confirm(
                              "Cancel this job and discard any queued text?",
                            )
                          )
                            action.mutate({ id: j.id, type: "cancel" });
                        }}
                      >
                        Cancel
                      </Button>
                    )}
                    {expanded === j.id && (
                      <JobHistory
                        id={j.id}
                        version={[j.state, j.attempts, j.updated_at].join("-")}
                      />
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
