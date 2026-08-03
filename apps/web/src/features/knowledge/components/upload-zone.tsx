"use client";

import { useCallback, useState } from "react";
import { useDropzone } from "react-dropzone";
import { FileUp, FileWarning, Loader2, RotateCw, X } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { documentRegistry } from "@/features/knowledge/registry";
import { uploadDocument } from "@/lib/documents";
import { cn, formatBytes } from "@/lib/utils";

interface PendingUpload {
  id: string;
  file: File;
  status: "uploading" | "failed";
  error?: string;
}

export function UploadZone({ onUploaded }: { onUploaded: () => void }) {
  const [pending, setPending] = useState<PendingUpload[]>([]);

  const upload = useCallback(
    async (item: PendingUpload) => {
      setPending((prev) =>
        prev.map((p) =>
          p.id === item.id ? { ...p, status: "uploading", error: undefined } : p,
        ),
      );
      try {
        const result = await uploadDocument(item.file);
        documentRegistry.add({
          id: result.document.id,
          filename: result.document.filename,
          content_type: result.document.content_type,
          chunk_count: result.chunk_count,
          size: item.file.size,
          uploaded_at: Date.now(),
        });
        setPending((prev) => prev.filter((p) => p.id !== item.id));
        toast.success(`${item.file.name} processed`, {
          description: `${result.chunk_count} chunks · ${result.embedding_model}`,
        });
        onUploaded();
      } catch (err) {
        const message = err instanceof Error ? err.message : "Upload failed";
        setPending((prev) =>
          prev.map((p) =>
            p.id === item.id ? { ...p, status: "failed", error: message } : p,
          ),
        );
        toast.error(`Couldn't process ${item.file.name}`, {
          description: message,
        });
      }
    },
    [onUploaded],
  );

  const onDrop = useCallback(
    (accepted: File[]) => {
      for (const file of accepted) {
        const item: PendingUpload = {
          id: crypto.randomUUID(),
          file,
          status: "uploading",
        };
        setPending((prev) => [...prev, item]);
        void upload(item);
      }
    },
    [upload],
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      "application/pdf": [".pdf"],
      "text/plain": [".txt"],
      "text/markdown": [".md", ".markdown"],
    },
  });

  const uploadingCount = pending.filter((p) => p.status === "uploading").length;

  return (
    <div>
      <div
        {...getRootProps()}
        className={cn(
          "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-6 py-10 text-center transition-all duration-150",
          isDragActive
            ? "border-primary/60 bg-primary/5 shadow-glow-sm"
            : "border-border bg-surface/40 hover:border-primary/30 hover:bg-surface/70",
        )}
      >
        <input {...getInputProps()} aria-label="Upload documents" />
        {uploadingCount > 0 ? (
          <>
            <Loader2 className="h-6 w-6 animate-spin text-primary" />
            <p className="text-[13px] text-muted-foreground">
              Processing {uploadingCount}{" "}
              {uploadingCount === 1 ? "document" : "documents"} — chunking and
              embedding…
            </p>
          </>
        ) : (
          <>
            <div className="flex h-10 w-10 items-center justify-center rounded-lg border bg-surface">
              <FileUp className="h-5 w-5 text-muted-foreground" />
            </div>
            <p className="text-[13px] font-medium">
              {isDragActive
                ? "Drop to ingest"
                : "Drop documents or click to browse"}
            </p>
            <p className="text-[11px] text-subtle">
              PDF, TXT, Markdown — chunked, embedded, and ready to cite
            </p>
          </>
        )}
      </div>

      {pending.length > 0 && (
        <ul className="mt-2 space-y-1.5" aria-label="Uploads in progress">
          {pending.map((item) => (
            <li
              key={item.id}
              className={cn(
                "flex items-center gap-2.5 rounded-lg border bg-surface px-3 py-2",
                item.status === "failed" && "border-destructive/40",
              )}
            >
              {item.status === "uploading" ? (
                <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-primary" />
              ) : (
                <FileWarning className="h-3.5 w-3.5 shrink-0 text-destructive" />
              )}
              <span className="min-w-0 flex-1 truncate text-[12px]">
                {item.file.name}
              </span>
              <span className="font-mono text-[10px] text-subtle">
                {formatBytes(item.file.size)}
              </span>
              {item.status === "failed" && (
                <>
                  <Button
                    variant="ghost"
                    size="xs"
                    className="gap-1"
                    onClick={() => void upload(item)}
                  >
                    <RotateCw />
                    Retry
                  </Button>
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    aria-label={`Dismiss ${item.file.name}`}
                    onClick={() =>
                      setPending((prev) => prev.filter((p) => p.id !== item.id))
                    }
                  >
                    <X />
                  </Button>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
