/**
 * Documents list — forward contract for GET /api/v1/documents
 * (→ { items: DocumentRead[] } | DocumentRead[]). The backend exposes
 * upload / get / search / delete but no list endpoint yet, so this is
 * capability-probed; while unavailable the knowledge library falls back
 * to the device-local upload registry.
 */
import { api, ApiClientError } from "@/lib/api-client";
import type { DocumentRead } from "@/lib/api-types";

export interface LibraryDoc {
  id: string;
  filename: string;
  content_type: string;
  chunk_count?: number;
  size?: number;
  uploaded_at: number;
}

let probe: Promise<boolean> | null = null;

export function documentsApiAvailable(): Promise<boolean> {
  if (typeof window === "undefined") return Promise.resolve(false);
  if (!probe) {
    probe = api
      .get<unknown>("/api/v1/documents")
      .then(() => true)
      .catch((err) => {
        if (
          err instanceof ApiClientError &&
          ![404, 405, 501].includes(err.status)
        ) {
          probe = null;
        }
        return false;
      });
  }
  return probe;
}

if (typeof window !== "undefined") {
  window.addEventListener("online", () => {
    probe = null;
  });
}

function unwrapList(data: unknown): DocumentRead[] {
  if (Array.isArray(data)) return data as DocumentRead[];
  if (
    data &&
    typeof data === "object" &&
    Array.isArray((data as { items?: unknown }).items)
  ) {
    return (data as { items: DocumentRead[] }).items;
  }
  return [];
}

export async function listDocuments(): Promise<LibraryDoc[]> {
  const data = await api.get<unknown>("/api/v1/documents");
  return unwrapList(data).map((doc) => {
    const explicitCount = (doc as { chunk_count?: number }).chunk_count;
    return {
      id: doc.id,
      filename: doc.filename,
      content_type: doc.content_type,
      chunk_count:
        typeof explicitCount === "number"
          ? explicitCount
          : doc.chunks?.length || undefined,
      size:
        typeof doc.doc_metadata?.["size"] === "number"
          ? (doc.doc_metadata["size"] as number)
          : undefined,
      uploaded_at: new Date(doc.created_at).getTime(),
    };
  });
}
