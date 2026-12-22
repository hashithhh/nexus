import { getTokenFromStorage, refreshAccessToken } from "@/lib/api-client";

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
    token = await refreshAccessToken(token);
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
  const stem = title.replace(/[^\p{L}\p{N}\p{M} _-]+/gu, "_").slice(0, 60) || "conversation";
  anchor.download = `${stem}.${format === "json" ? "json" : "md"}`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(objectUrl);
}
