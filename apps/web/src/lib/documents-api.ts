/**
 * Documents list — GET /api/v1/documents
 * (→ { items: DocumentRead[] } | DocumentRead[]).
 *
 * This was capability-probed, with a device-local localStorage registry as
 * the fallback, from before the list endpoint existed. It has existed since
 * Phase 4 (`routers/documents.py`), and the fallback meant a user's library
 * looked empty on any second device — so both were removed on 2026-08-06.
 */
import { api } from "@/lib/api-client";
import type { DocumentRead } from "@/lib/api-types";

export interface LibraryDoc {
  id: string;
  filename: string;
  content_type: string;
  chunk_count?: number;
  size?: number;
  uploaded_at: number;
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
