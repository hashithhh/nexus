/**
 * Document upload. The server reads the file, queues the slow part (embedding)
 * for a background worker, and answers at once. This waits for that job.
 */
import { api, ApiClientError } from "@/lib/api-client";
import type { Job } from "@/lib/api-types";

const FIRST_CHECK_MS = 300;
const SLOWEST_CHECK_MS = 3_000;
const GIVE_UP_MS = 10 * 60_000;
/** Status checks that may fail in a row, such as during a short network drop. */
const MAX_FAILED_CHECKS = 5;

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Resolves once the document can be searched. */
export async function uploadDocument(file: File): Promise<void> {
  const form = new FormData();
  form.append("file", file);
  let job: Job;
  try {
    job = await api.post<Job>("/api/v1/jobs/ingest", form, {
      headers: { "Idempotency-Key": crypto.randomUUID() },
    });
  } catch (error) {
    // Local development on SQLite has no queue.
    if (error instanceof ApiClientError && error.code === "queue_unavailable") {
      await api.post("/api/v1/documents/upload", form);
      return;
    }
    throw error;
  }
  await finished(job);
}

async function finished(job: Job): Promise<void> {
  const deadline = Date.now() + GIVE_UP_MS;
  let delay = FIRST_CHECK_MS;
  let failedChecks = 0;
  while (job.state === "queued" || job.state === "running") {
    if (Date.now() > deadline) {
      throw new Error("Still processing. Follow this file in Activity.");
    }
    await wait(delay);
    delay = Math.min(delay * 1.5, SLOWEST_CHECK_MS);
    try {
      job = await api.get<Job>(`/api/v1/jobs/${job.id}`);
      failedChecks = 0;
    } catch (error) {
      if (++failedChecks >= MAX_FAILED_CHECKS) throw error;
    }
  }
  if (job.state === "cancelled") throw new Error("This upload was cancelled.");
  if (job.state !== "completed") {
    throw new Error("Nexus couldn't process this file. Try again.");
  }
}
