"use client";

import { useCallback, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatDistanceToNow } from "date-fns";
import { FileText, Library, Search, Trash2, X } from "lucide-react";
import { toast } from "sonner";

import { EmptyState } from "@/components/shared/empty-state";
import { SimilarityBar } from "@/components/shared/similarity-bar";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ChunkInspector } from "@/components/shared/chunk-inspector";
import { UploadZone } from "@/features/knowledge/components/upload-zone";
import { documentRegistry } from "@/features/knowledge/registry";
import { api } from "@/lib/api-client";
import type { DocumentSearchResponse } from "@/lib/api-types";
import {
  documentsApiAvailable,
  listDocuments,
  type LibraryDoc,
} from "@/lib/documents-api";
import { qk } from "@/lib/query-keys";
import { cn, formatBytes } from "@/lib/utils";

const SORTS = [
  { id: "recent", label: "Recent" },
  { id: "name", label: "Name" },
  { id: "chunks", label: "Chunks" },
] as const;

type SortId = (typeof SORTS)[number]["id"];

function typeLabel(contentType: string): string {
  if (contentType.includes("pdf")) return "PDF";
  if (contentType.includes("markdown")) return "MD";
  if (contentType.includes("plain")) return "TXT";
  return contentType.split("/")[1]?.toUpperCase().slice(0, 4) ?? "DOC";
}

export default function KnowledgePage() {
  const queryClient = useQueryClient();
  const [searchInput, setSearchInput] = useState("");
  const [activeSearch, setActiveSearch] = useState("");
  const [inspecting, setInspecting] = useState<{
    documentId: string;
    chunkId?: string;
  } | null>(null);
  const [deleting, setDeleting] = useState<LibraryDoc | null>(null);
  const [sortBy, setSortBy] = useState<SortId>("recent");
  const [nameFilter, setNameFilter] = useState("");

  const { data: library, refetch } = useQuery({
    queryKey: qk.documents,
    queryFn: async (): Promise<{ docs: LibraryDoc[]; remote: boolean }> => {
      if (await documentsApiAvailable()) {
        try {
          return { docs: await listDocuments(), remote: true };
        } catch {
          /* fall back to the device registry below */
        }
      }
      return { docs: documentRegistry.list(), remote: false };
    },
  });
  const documents = useMemo(() => library?.docs ?? [], [library]);

  const visibleDocs = useMemo(() => {
    const filtered = nameFilter.trim()
      ? documents.filter((d) =>
          d.filename.toLowerCase().includes(nameFilter.trim().toLowerCase()),
        )
      : documents;
    return [...filtered].sort((a, b) => {
      if (sortBy === "name") return a.filename.localeCompare(b.filename);
      if (sortBy === "chunks") return (b.chunk_count ?? 0) - (a.chunk_count ?? 0);
      return b.uploaded_at - a.uploaded_at;
    });
  }, [documents, nameFilter, sortBy]);

  const searchQuery = useQuery({
    queryKey: ["documents", "search", activeSearch],
    queryFn: () =>
      api.post<DocumentSearchResponse>("/api/v1/documents/search", {
        query: activeSearch,
        limit: 12,
      }),
    enabled: !!activeSearch,
  });

  const deleteMutation = useMutation({
    mutationFn: async (entry: LibraryDoc) => {
      await api.delete(`/api/v1/documents/${entry.id}`);
      documentRegistry.remove(entry.id);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: qk.documents });
      setDeleting(null);
      toast.success("Document removed from the knowledge base");
    },
    onError: () => toast.error("Couldn't delete the document. Try again."),
  });

  const onUploaded = useCallback(() => void refetch(), [refetch]);

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6">
      <header className="mb-5">
        <h2 className="font-display text-xl font-semibold tracking-tight">
          Knowledge
        </h2>
        <p className="mt-0.5 text-[13px] text-muted-foreground">
          Documents Nexus can retrieve from and cite in its answers.
        </p>
      </header>

      <UploadZone onUploaded={onUploaded} />

      <section className="mt-6" aria-label="Search the knowledge base">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setActiveSearch(searchInput.trim());
          }}
        >
          <div className="relative flex-1">
            <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-subtle" />
            <Input
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search across all documents semantically…"
              aria-label="Search documents"
              className="pl-9"
            />
          </div>
          <Button type="submit" variant="secondary">
            Search
          </Button>
          {activeSearch && (
            <Button
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Clear search"
              onClick={() => {
                setActiveSearch("");
                setSearchInput("");
              }}
            >
              <X />
            </Button>
          )}
        </form>

        {activeSearch && (
          <div className="mt-3 space-y-2">
            {searchQuery.isLoading && (
              <p className="py-4 text-center text-[13px] text-subtle">
                Searching embeddings…
              </p>
            )}
            {searchQuery.data?.results.map((result) => (
              <button
                key={result.chunk_id}
                onClick={() =>
                  setInspecting({
                    documentId: result.document_id,
                    chunkId: result.chunk_id,
                  })
                }
                className="block w-full rounded-lg border bg-surface p-3.5 text-left transition-colors hover:border-nexus-cyan/40"
              >
                <div className="mb-1.5 flex items-center gap-2">
                  <FileText className="h-3.5 w-3.5 text-muted-foreground" />
                  <span className="truncate text-[12px] font-medium">
                    {result.filename}
                  </span>
                  <SimilarityBar score={result.score} className="ml-auto" />
                </div>
                <p className="line-clamp-3 text-[12.5px] leading-relaxed text-muted-foreground">
                  {result.text}
                </p>
              </button>
            ))}
            {searchQuery.data && searchQuery.data.results.length === 0 && (
              <p className="py-4 text-center text-[13px] text-subtle">
                No matching passages. Try a broader phrasing.
              </p>
            )}
          </div>
        )}
      </section>

      <section className="mt-8" aria-label="Uploaded documents">
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <h3 className="text-[11px] font-medium uppercase tracking-wider text-subtle">
            {library?.remote
              ? "Library"
              : "Library · uploaded from this device"}
          </h3>
          <div className="ml-auto flex items-center gap-1.5">
            <Input
              value={nameFilter}
              onChange={(e) => setNameFilter(e.target.value)}
              placeholder="Filter by name…"
              aria-label="Filter documents by name"
              className="h-8 w-40 text-xs"
            />
            <div
              className="flex items-center gap-0.5 rounded-md border p-0.5"
              role="group"
              aria-label="Sort documents"
            >
              {SORTS.map((sort) => (
                <button
                  key={sort.id}
                  onClick={() => setSortBy(sort.id)}
                  aria-pressed={sortBy === sort.id}
                  className={cn(
                    "rounded px-2 py-1 text-[11px] font-medium transition-colors",
                    sortBy === sort.id
                      ? "bg-accent text-foreground"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {sort.label}
                </button>
              ))}
            </div>
          </div>
        </div>
        {documents.length === 0 ? (
          <EmptyState
            icon={Library}
            title="No documents yet"
            description="Upload research papers, notes, or docs above — Nexus chunks and embeds them for grounded answers."
          />
        ) : visibleDocs.length === 0 ? (
          <p className="py-6 text-center text-[13px] text-subtle">
            No documents match “{nameFilter}”.
          </p>
        ) : (
          <div className="grid gap-2 sm:grid-cols-2">
            {visibleDocs.map((doc) => (
              <div
                key={doc.id}
                className="group flex items-start gap-3 rounded-lg border bg-surface p-3.5 transition-colors hover:border-border"
              >
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md border bg-background/60">
                  <FileText className="h-4 w-4 text-muted-foreground" />
                </div>
                <div className="min-w-0 flex-1">
                  <button
                    onClick={() => setInspecting({ documentId: doc.id })}
                    className="block w-full truncate text-left text-[13px] font-medium hover:text-primary"
                  >
                    {doc.filename}
                  </button>
                  <p className="mt-0.5 text-[11px] text-subtle">
                    {typeLabel(doc.content_type)}
                    {doc.size !== undefined && <> · {formatBytes(doc.size)}</>}
                    {doc.chunk_count !== undefined && (
                      <> · {doc.chunk_count} chunks</>
                    )}{" "}
                    · {formatDistanceToNow(doc.uploaded_at, { addSuffix: true })}
                  </p>
                </div>
                <Button
                  variant="ghost"
                  size="icon-xs"
                  aria-label={`Delete ${doc.filename}`}
                  className="opacity-0 transition-opacity hover:text-destructive focus-visible:opacity-100 group-hover:opacity-100"
                  onClick={() => setDeleting(doc)}
                >
                  <Trash2 />
                </Button>
              </div>
            ))}
          </div>
        )}
      </section>

      <ChunkInspector
        documentId={inspecting?.documentId ?? null}
        highlightChunkId={inspecting?.chunkId}
        onClose={() => setInspecting(null)}
      />

      <AlertDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete document</AlertDialogTitle>
            <AlertDialogDescription>
              “{deleting?.filename}” and its chunks will be removed from the
              knowledge base. Nexus will no longer cite it.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => deleting && deleteMutation.mutate(deleting)}
            >
              {deleteMutation.isPending ? "Deleting…" : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
