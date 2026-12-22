/**
 * Document upload — multipart, so it bypasses the JSON api client.
 * Matches POST /api/v1/documents/upload (file + optional metadata JSON).
 */
import {
  ApiClientError,
  getTokenFromStorage,
  refreshAccessToken,
} from "@/lib/api-client";
import type { DocumentUploadResponse } from "@/lib/api-types";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export async function uploadDocument(
  file: File,
  metadata?: Record<string, unknown>,
): Promise<DocumentUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  if (metadata) form.append("metadata", JSON.stringify(metadata));

  const headers: Record<string, string> = {};
  const token = getTokenFromStorage();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let res = await fetch(`${API_BASE}/api/v1/documents/upload`, {
    method: "POST",
    headers,
    body: form,
  });

  if (res.status === 401) {
    const fresh = await refreshAccessToken(token);
    if (fresh) {
      headers["Authorization"] = `Bearer ${fresh}`;
      res = await fetch(`${API_BASE}/api/v1/documents/upload`, {
        method: "POST",
        headers,
        body: form,
      });
    }
  }

  if (!res.ok) {
    const err = await res
      .json()
      .catch(() => ({ error: { code: "unknown", message: res.statusText } }));
    const error = err?.error ?? { code: "unknown", message: res.statusText };
    throw new ApiClientError(res.status, error.code, error, error.message);
  }

  return res.json() as Promise<DocumentUploadResponse>;
}
