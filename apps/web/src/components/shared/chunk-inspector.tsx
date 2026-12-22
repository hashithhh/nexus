"use client";

import { useQuery } from "@tanstack/react-query";
import { format } from "date-fns";

import { Badge } from "@/components/ui/badge";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { api } from "@/lib/api-client";
import type { DocumentRead } from "@/lib/api-types";
import { pageLabel } from "@/lib/pages";
import { qk } from "@/lib/query-keys";

interface ChunkInspectorProps {
  documentId: string | null;
  highlightChunkId?: string;
  onClose: () => void;
}

export function ChunkInspector({
  documentId,
  highlightChunkId,
  onClose,
}: ChunkInspectorProps) {
  const { data: document, isLoading } = useQuery({
    queryKey: qk.document(documentId ?? "none"),
    queryFn: () => api.get<DocumentRead>(`/api/v1/documents/${documentId}`),
    enabled: !!documentId,
  });

  return (
    <Sheet open={!!documentId} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" className="flex w-full flex-col sm:max-w-xl">
        <SheetHeader className="shrink-0 border-b">
          <SheetTitle className="truncate pr-8">
            {document?.filename ?? "Document"}
          </SheetTitle>
          <SheetDescription>
            {document ? (
              <>
                {document.content_type} · {document.chunks.length} chunks ·
                added {format(new Date(document.created_at), "MMM d, yyyy")}
              </>
            ) : (
              "Inspecting chunks"
            )}
          </SheetDescription>
        </SheetHeader>

        <ScrollArea className="min-h-0 flex-1">
          <div className="space-y-3 p-4">
            {isLoading &&
              Array.from({ length: 4 }, (_, i) => (
                <Skeleton key={i} className="h-24 w-full" />
              ))}
            {document?.chunks.map((chunk) => (
              <div
                key={chunk.id}
                className={
                  chunk.id === highlightChunkId
                    ? "rounded-lg border border-nexus-cyan/50 bg-nexus-cyan/5 p-3.5 shadow-glow-cyan"
                    : "rounded-lg border bg-surface p-3.5"
                }
              >
                <div className="mb-2 flex items-center gap-2">
                  <Badge variant="outline">#{chunk.chunk_index}</Badge>
                  {pageLabel(
                    chunk.chunk_metadata["page_start"],
                    chunk.chunk_metadata["page_end"],
                  ) && (
                    <Badge variant="outline">
                      {pageLabel(
                        chunk.chunk_metadata["page_start"],
                        chunk.chunk_metadata["page_end"],
                      )}
                    </Badge>
                  )}
                  <span className="font-mono text-[10px] text-subtle">
                    {chunk.token_count} tokens · chars {chunk.start_char}–
                    {chunk.end_char}
                  </span>
                  {chunk.id === highlightChunkId && (
                    <Badge variant="info">matched</Badge>
                  )}
                </div>
                <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-foreground/90">
                  {chunk.text}
                </p>
              </div>
            ))}
            {document && document.chunks.length === 0 && (
              <p className="py-8 text-center text-[13px] text-subtle">
                No chunks stored for this document.
              </p>
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  );
}
