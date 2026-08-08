/**
 * Backend sessions API client — server-side conversation persistence:
 *
 *   GET    /api/v1/sessions                 → { items: RemoteSession[] } | RemoteSession[]
 *   POST   /api/v1/sessions                 → RemoteSession        (accepts client id)
 *   GET    /api/v1/sessions/:id             → RemoteSession        (with messages)
 *   PATCH  /api/v1/sessions/:id             → RemoteSession        (title / pinned)
 *   DELETE /api/v1/sessions/:id             → 200/204
 *   POST   /api/v1/sessions/:id/messages    → 200/201              ({ messages } bulk replace)
 *
 * A `sessionsApiAvailable()` probe guarded every one of these until
 * 2026-08-06, left over from when the endpoints were still being written.
 * They all ship, so the probe only added a request and a failure mode.
 */
import { api, ApiClientError } from "@/lib/api-client";
import type { ChatSession, StoredMessage } from "@/lib/sessions";

export interface RemoteSession {
  id: string;
  title: string;
  pinned?: boolean;
  created_at: string | number;
  updated_at: string | number;
  messages?: StoredMessage[];
}

function toMillis(value: string | number): number {
  return typeof value === "number" ? value : new Date(value).getTime();
}

export function remoteToLocal(remote: RemoteSession): ChatSession {
  return {
    id: remote.id,
    title: remote.title,
    pinned: remote.pinned ?? false,
    createdAt: toMillis(remote.created_at),
    updatedAt: toMillis(remote.updated_at),
    messages: remote.messages ?? [],
  };
}

function unwrapList(data: unknown): RemoteSession[] {
  if (Array.isArray(data)) return data as RemoteSession[];
  if (data && typeof data === "object" && Array.isArray((data as { items?: unknown }).items)) {
    return (data as { items: RemoteSession[] }).items;
  }
  return [];
}

export const sessionsApi = {
  async list(): Promise<ChatSession[]> {
    const data = await api.get<unknown>("/api/v1/sessions");
    return unwrapList(data).map(remoteToLocal);
  },

  async get(id: string): Promise<ChatSession | undefined> {
    try {
      const data = await api.get<RemoteSession>(`/api/v1/sessions/${id}`);
      return remoteToLocal(data);
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 404) return undefined;
      throw err;
    }
  },

  async create(session: ChatSession): Promise<void> {
    await api.post("/api/v1/sessions", {
      id: session.id,
      title: session.title,
      pinned: session.pinned,
    });
  },

  async update(
    id: string,
    patch: { title?: string; pinned?: boolean },
  ): Promise<void> {
    await api.patch(`/api/v1/sessions/${id}`, patch);
  },

  async saveMessages(id: string, messages: StoredMessage[]): Promise<void> {
    await api.post(`/api/v1/sessions/${id}/messages`, { messages });
  },

  async remove(id: string): Promise<void> {
    await api.delete(`/api/v1/sessions/${id}`);
  },
};
