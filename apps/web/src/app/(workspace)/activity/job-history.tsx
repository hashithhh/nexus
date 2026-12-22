import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api-client";
import { useAuthStore } from "@/store/auth-store";

const labels = {
  submitted: "Added to queue",
  claimed: "Worker started",
  reclaimed: "Replacement worker took over after lease expiry",
  retry_scheduled: "Automatic retry scheduled",
  dead: "Retry limit reached",
  retried: "Manually requeued",
  cancelled: "Cancelled",
  completed: "Result saved",
  snapshot: "Status before history tracking",
};

type Transition = {
  event: keyof typeof labels;
  state: string;
  attempt: number;
  occurred_at: string;
  error_code: string | null;
};

export function JobHistory({ id, version }: { id: string; version: string }) {
  const owner = useAuthStore((s) => s.user?.id);
  const history = useQuery({
    queryKey: ["job-history", owner, id, version],
    enabled: !!owner,
    queryFn: () =>
      api.get<{ events: Transition[]; truncated: boolean }>(
        `/api/v1/jobs/${id}/events`,
      ),
    refetchOnMount: "always",
  });
  if (history.isError)
    return (
      <p className="w-full text-sm" role="alert">
        Couldn’t load history.{" "}
        <button className="underline" onClick={() => void history.refetch()}>
          Try again
        </button>
      </p>
    );
  if (!history.data)
    return (
      <p className="w-full text-sm" role="status">
        Loading history…
      </p>
    );
  const { events, truncated } = history.data;
  return (
    <div className="w-full rounded-lg bg-muted/40 px-4 py-3 text-xs">
      <div className="mb-2 flex flex-wrap justify-between gap-2 text-muted-foreground">
        <span>
          Job <code>{id.slice(0, 8)}</code> ·{" "}
          {truncated ? "Latest 100 transitions" : "Job history"}
        </span>
        <span>Time since previous event</span>
      </div>
      {!events.length && <p>No transitions recorded.</p>}
      <ol aria-label="Job history">
        {events.map((event, index) => {
          const time = new Date(event.occurred_at);
          const gap = index
            ? time.getTime() - Date.parse(events[index - 1].occurred_at)
            : null;
          return (
            <li
              key={index}
              className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t py-2"
            >
              <time
                dateTime={event.occurred_at}
                title={time.toLocaleString()}
                className="tabular-nums text-muted-foreground"
              >
                {time.toLocaleTimeString()}
              </time>
              <span className="font-medium">
                {labels[event.event] ?? event.state}
                {event.event === "snapshot" && " · " + event.state}
              </span>
              {!!event.attempt && (
                <span className="text-muted-foreground">
                  Attempt {event.attempt}
                </span>
              )}
              {event.error_code && (
                <code className="break-all text-destructive">
                  {event.error_code}
                </code>
              )}
              {gap !== null && gap >= 0 && (
                <span className="ml-auto tabular-nums">
                  {gap < 1000 ? gap + " ms" : (gap / 1000).toFixed(2) + " s"}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
