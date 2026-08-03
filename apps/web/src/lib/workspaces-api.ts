/**
 * Workspace / collaboration API client — Phase 5.
 *
 * Thin typed wrappers over the shared `api` client. Wire shapes mirror
 * apps/api/app/schemas/workspaces.py exactly (snake_case fields kept).
 */

import { api, getTokenFromStorage, refreshAccessToken } from "@/lib/api-client";

export type WorkspaceRole = "owner" | "admin" | "member" | "viewer";

export interface Workspace {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  created_at: string;
  updated_at: string;
  my_role: WorkspaceRole;
  member_count: number;
}

export interface WorkspaceMember {
  user_id: string;
  email: string;
  full_name: string | null;
  role: WorkspaceRole;
  joined_at: string;
}

export interface SharedSession {
  id: string;
  title: string;
  pinned: boolean;
  workspace_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface SharedMemory {
  id: string;
  owner_id: string | null;
  workspace_id: string | null;
  memory_type: string;
  content: string;
  memory_metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

interface Paged<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

/** True when the caller can manage members/settings of the workspace. */
export function canManage(role: WorkspaceRole): boolean {
  return role === "owner" || role === "admin";
}

/** True when the caller can share content into the workspace. */
export function canShare(role: WorkspaceRole): boolean {
  return role !== "viewer";
}

export const workspacesApi = {
  list: () => api.get<Workspace[]>("/api/v1/workspaces"),
  create: (name: string, description?: string) =>
    api.post<Workspace>("/api/v1/workspaces", { name, description }),
  update: (id: string, patch: { name?: string; description?: string }) =>
    api.patch<Workspace>(`/api/v1/workspaces/${id}`, patch),
  remove: (id: string) =>
    api.delete<{ message: string }>(`/api/v1/workspaces/${id}`),

  members: (id: string) =>
    api.get<WorkspaceMember[]>(`/api/v1/workspaces/${id}/members`),
  invite: (id: string, email: string, role: WorkspaceRole) =>
    api.post<WorkspaceMember>(`/api/v1/workspaces/${id}/members`, { email, role }),
  setRole: (id: string, userId: string, role: WorkspaceRole) =>
    api.patch<WorkspaceMember>(`/api/v1/workspaces/${id}/members/${userId}`, {
      role,
    }),
  removeMember: (id: string, userId: string) =>
    api.delete<{ message: string }>(`/api/v1/workspaces/${id}/members/${userId}`),

  sharedSessions: (id: string) =>
    api.get<Paged<SharedSession>>(`/api/v1/workspaces/${id}/sessions`),
  sharedMemories: (id: string) =>
    api.get<Paged<SharedMemory>>(`/api/v1/workspaces/${id}/memories`),

  shareSession: (sessionId: string, workspaceId: string | null) =>
    api.patch<SharedSession>(`/api/v1/sessions/${sessionId}`, {
      workspace_id: workspaceId,
    }),
  shareMemory: (memoryId: string, workspaceId: string | null) =>
    api.patch<SharedMemory>(`/api/v1/memories/${memoryId}`, {
      workspace_id: workspaceId,
    }),
};

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/**
 * Download a conversation export. Uses fetch (not a plain <a href>) so the
 * bearer token rides along, then hands the blob to the browser.
 */
export async function downloadSessionExport(
  sessionId: string,
  format: "markdown" | "json",
  title: string,
): Promise<void> {
  const url = `${API_BASE}/api/v1/sessions/${sessionId}/export?format=${format}`;
  let token = getTokenFromStorage();
  let response = await fetch(url, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (response.status === 401) {
    token = await refreshAccessToken();
    response = await fetch(url, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
  }
  if (!response.ok) {
    throw new Error(`Export failed (${response.status})`);
  }
  const blob = await response.blob();
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  const stem = title.replace(/[^\w -]+/g, "_").slice(0, 60) || "conversation";
  anchor.download = `${stem}.${format === "json" ? "json" : "md"}`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}

/** WebSocket URL for a workspace room (token in query — WS can't set headers). */
export function workspaceSocketUrl(workspaceId: string): string | null {
  const token = getTokenFromStorage();
  if (!token) return null;
  const base = API_BASE.replace(/^http/, "ws");
  return `${base}/api/v1/ws/workspaces/${workspaceId}?token=${encodeURIComponent(token)}`;
}
