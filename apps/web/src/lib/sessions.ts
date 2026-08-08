/**
 * Conversation persistence — the backend is the source of truth.
 *
 * This module used to keep an IndexedDB copy of every conversation, mirror
 * each mutation to the API behind a capability probe, and reconcile the two
 * with a latest-wins merge. That machinery existed because the sessions
 * endpoints had not been written yet. They have been for some time
 * (`routers/sessions.py`), so the mirror, the probe, the merge, and the
 * orphan-pruning heuristics were removed on 2026-08-06 — they were
 * reconciling the server against a cache that only ever shadowed it, and the
 * failure modes (a stale local row resurrecting a deleted conversation) were
 * real while the offline support was not: a conversation needs the API to
 * produce an answer anyway.
 *
 * Every call here is a request. React Query handles caching and refetching.
 */
import type { SourceRef } from "@/lib/api-client";
import { sessionsApi } from "@/lib/sessions-api";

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
  /** Content-safety flag (Phase 9) — set when the response was flagged. */
  flagged?: boolean;
  flaggedCategories?: string[];
  /**
   * The server's id for this turn, taken from the SSE envelope. Distinct from
   * `id`, which is client-generated; only this one addresses the attribution
   * API. Absent on user turns and on pre-Phase-6 history.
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

export const sessionRepo = {
  list(): Promise<ChatSession[]> {
    return sessionsApi.list();
  },

  get(id: string): Promise<ChatSession | undefined> {
    return sessionsApi.get(id);
  },

  /**
   * The id is minted here rather than by the server so the caller can route
   * to /chat/:id immediately, without waiting for the round trip.
   */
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
    await sessionsApi.create(session);
    return session;
  },

  saveMessages(id: string, messages: StoredMessage[]): Promise<void> {
    return sessionsApi.saveMessages(id, messages);
  },

  rename(id: string, title: string): Promise<void> {
    const next = title.trim();
    if (!next) return Promise.resolve();
    return sessionsApi.update(id, { title: next });
  },

  /** `pinned` is the desired new value — callers already hold the current one. */
  togglePin(id: string, pinned: boolean): Promise<void> {
    return sessionsApi.update(id, { pinned });
  },

  remove(id: string): Promise<void> {
    return sessionsApi.remove(id);
  },
};
