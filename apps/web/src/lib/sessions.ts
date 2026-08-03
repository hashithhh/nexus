/**
 * Conversation persistence — backend-first with local fallback.
 *
 * IndexedDB is always written first (instant, offline-safe, optimistic);
 * when the backend sessions API is available (capability-probed in
 * sessions-api.ts) every mutation is mirrored to it best-effort and
 * reads prefer the server. `syncSessions()` reconciles both directions
 * with updatedAt latest-wins. Until the API ships, behavior is identical
 * to the original local-only repository.
 */
import type { SourceRef } from "@/lib/api-client";
import { idbClear, idbDelete, idbGet, idbGetAll, idbPut } from "@/lib/idb";
import { sessionsApi, sessionsApiAvailable } from "@/lib/sessions-api";

export interface StoredToolCall {
  tool: string;
  agentName?: string;
  input?: unknown;
  output?: unknown;
  isError?: boolean;
  durationMs?: number;
}

export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  agentName?: string;
  modelUsed?: string;
  error?: boolean;
  /** True when the response was cut off by the user pressing stop. */
  interrupted?: boolean;
  /** Retrieved references the answer is grounded in (v2 stream events). */
  sources?: SourceRef[];
  /** Tools executed while producing the answer (v2 stream events). */
  toolCalls?: StoredToolCall[];
  /** Reasoning trace emitted via `thinking` events. */
  reasoning?: string;
  /**
   * The server's id for this turn, taken from the SSE envelope. Distinct from
   * `id`, which is client-generated and offline-safe; only this one addresses
   * the attribution API. Absent on user turns and on pre-Phase-6 history.
   */
  serverMessageId?: string;
  createdAt: number;
}

export interface ChatSession {
  id: string;
  title: string;
  pinned: boolean;
  createdAt: number;
  updatedAt: number;
  messages: StoredMessage[];
}

function makeTitle(query: string): string {
  const cleaned = query.replace(/\s+/g, " ").trim();
  return cleaned.length > 48 ? `${cleaned.slice(0, 48)}…` : cleaned || "New chat";
}

export function newMessageId(): string {
  return crypto.randomUUID();
}

const byUpdatedAt = (a: ChatSession, b: ChatSession) =>
  b.updatedAt - a.updatedAt;

/** Latest-wins merge; never lets a message-less remote row erase local messages. */
function mergeSession(local: ChatSession, remote: ChatSession): ChatSession {
  const winner = remote.updatedAt >= local.updatedAt ? remote : local;
  return {
    ...winner,
    messages: winner.messages.length
      ? winner.messages
      : winner === remote
        ? local.messages
        : remote.messages,
  };
}

/** Swallows mirror failures — syncSessions reconciles on the next pass. */
function mirror(operation: Promise<unknown>): void {
  void operation.catch(() => {});
}

/**
 * Per-session mirror ordering. Backend writes for one session are chained
 * so they arrive in causal order — without this, the create and the first
 * messages push leave the browser concurrently and the messages call can
 * reach the server before the session row exists (404 "Session not found"),
 * and two bulk message replaces can land out of order (stale overwrite).
 */
const mirrorChains = new Map<string, Promise<void>>();
/** Sessions with backend writes still in flight — never pruned as orphans. */
const pendingSync = new Set<string>();

function mirrorSequential(id: string, op: () => Promise<unknown>): void {
  pendingSync.add(id);
  const prev = mirrorChains.get(id) ?? Promise.resolve();
  const next = prev
    .then(op)
    .then(
      () => {},
      () => {},
    )
    .finally(() => {
      // Clear the flag only when this was the last queued op.
      if (mirrorChains.get(id) === next) pendingSync.delete(id);
    });
  mirrorChains.set(id, next);
}

/** Resolves once every queued backend write for the session has settled. */
function mirrorsSettled(id: string): Promise<void> {
  return mirrorChains.get(id) ?? Promise.resolve();
}

export const sessionRepo = {
  async list(): Promise<ChatSession[]> {
    const local = await idbGetAll<ChatSession>();
    if (!(await sessionsApiAvailable())) return local.sort(byUpdatedAt);

    try {
      const remote = await sessionsApi.list();
      const remoteIds = new Set(remote.map((s) => s.id));
      const merged = new Map(local.map((s) => [s.id, s]));
      for (const remoteSession of remote) {
        const localSession = merged.get(remoteSession.id);
        merged.set(
          remoteSession.id,
          localSession
            ? mergeSession(localSession, remoteSession)
            : remoteSession,
        );
      }
      // Prune local sessions the authoritative backend no longer has —
      // they were deleted (here or on another device). Sessions with a
      // sync still in flight (just created offline) are exempt so we
      // don't drop a row the backend simply hasn't received yet.
      for (const localSession of local) {
        if (!remoteIds.has(localSession.id) && !pendingSync.has(localSession.id)) {
          merged.delete(localSession.id);
          mirror(idbDelete(localSession.id));
        }
      }
      const result = [...merged.values()].sort(byUpdatedAt);
      for (const session of result) mirror(idbPut(session));
      return result;
    } catch {
      return local.sort(byUpdatedAt);
    }
  },

  async get(id: string): Promise<ChatSession | undefined> {
    const local = await idbGet<ChatSession>(id);
    if (!(await sessionsApiAvailable())) return local;

    try {
      // Never race our own pending writes — a freshly created session's
      // remote row may not exist until its mirror chain drains.
      await mirrorsSettled(id);
      const remote = await sessionsApi.get(id);
      if (!remote) return local;
      const merged = local ? mergeSession(local, remote) : remote;
      mirror(idbPut(merged));
      return merged;
    } catch {
      return local;
    }
  },

  async create(firstQuery: string): Promise<ChatSession> {
    const now = Date.now();
    const session: ChatSession = {
      id: crypto.randomUUID(),
      title: makeTitle(firstQuery),
      pinned: false,
      createdAt: now,
      updatedAt: now,
      messages: [],
    };
    await idbPut(session);
    if (await sessionsApiAvailable()) {
      mirrorSequential(session.id, () => sessionsApi.create(session));
    }
    return session;
  },

  async saveMessages(id: string, messages: StoredMessage[]): Promise<void> {
    const session = await idbGet<ChatSession>(id);
    if (!session) return;
    await idbPut<ChatSession>({ ...session, messages, updatedAt: Date.now() });
    if (await sessionsApiAvailable()) {
      mirrorSequential(id, () => sessionsApi.saveMessages(id, messages));
    }
  },

  async rename(id: string, title: string): Promise<void> {
    const session = await idbGet<ChatSession>(id);
    if (!session) return;
    const next = { ...session, title: title.trim() || session.title };
    await idbPut<ChatSession>(next);
    if (await sessionsApiAvailable()) {
      mirrorSequential(id, () => sessionsApi.update(id, { title: next.title }));
    }
  },

  async togglePin(id: string): Promise<void> {
    const session = await idbGet<ChatSession>(id);
    if (!session) return;
    const pinned = !session.pinned;
    await idbPut<ChatSession>({ ...session, pinned });
    if (await sessionsApiAvailable()) {
      mirrorSequential(id, () => sessionsApi.update(id, { pinned }));
    }
  },

  async remove(id: string): Promise<void> {
    await idbDelete(id);
    // Known limitation until a tombstone sync exists: if this delete
    // fails server-side, the session reappears on the next sync.
    if (await sessionsApiAvailable()) {
      mirrorSequential(id, () => sessionsApi.remove(id));
      void mirrorsSettled(id).then(() => mirrorChains.delete(id));
    }
  },

  async clearAll(): Promise<void> {
    await idbClear();
  },
};

/**
 * Two-way reconciliation: pull remote into the local cache, push local
 * sessions the server hasn't seen (or has older). Returns true when the
 * backend is available (callers invalidate queries on true).
 */
export async function syncSessions(): Promise<boolean> {
  if (!(await sessionsApiAvailable())) return false;
  try {
    const [local, remote] = await Promise.all([
      idbGetAll<ChatSession>(),
      sessionsApi.list(),
    ]);
    const remoteById = new Map(remote.map((s) => [s.id, s]));

    for (const remoteSession of remote) {
      const localSession = local.find((s) => s.id === remoteSession.id);
      const merged = localSession
        ? mergeSession(localSession, remoteSession)
        : remoteSession;
      mirror(idbPut(merged));
    }

    for (const localSession of local) {
      const remoteSession = remoteById.get(localSession.id);
      if (!remoteSession) {
        if (pendingSync.has(localSession.id)) {
          // Genuinely new offline session — finish pushing it.
          mirrorSequential(localSession.id, () =>
            sessionsApi.create(localSession),
          );
          mirrorSequential(localSession.id, () =>
            sessionsApi.saveMessages(localSession.id, localSession.messages),
          );
        } else {
          // Absent from the backend with no pending push → deleted
          // server-side. Prune locally instead of resurrecting it.
          mirror(idbDelete(localSession.id));
        }
      } else if (localSession.updatedAt > remoteSession.updatedAt) {
        mirrorSequential(localSession.id, () =>
          sessionsApi.saveMessages(localSession.id, localSession.messages),
        );
        mirrorSequential(localSession.id, () =>
          sessionsApi.update(localSession.id, {
            title: localSession.title,
            pinned: localSession.pinned,
          }),
        );
      }
    }
    return true;
  } catch {
    return false;
  }
}
