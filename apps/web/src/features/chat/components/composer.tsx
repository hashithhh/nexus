"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { FileText, Loader2, Mic, Paperclip, Send, Sparkles, Square, X } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { uploadDocument } from "@/lib/documents";
import { cn } from "@/lib/utils";

interface Attachment {
  id: string;
  name: string;
  status: "uploading" | "done" | "error";
  chunkCount?: number;
}

interface ComposerProps {
  isStreaming: boolean;
  onSend: (query: string) => void;
  onStop: () => void;
  autoFocus?: boolean;
}

const ACCEPTED = ".pdf,.txt,.md,.markdown";
const MAX_HEIGHT = 220;

export function Composer({
  isStreaming,
  onSend,
  onStop,
  autoFocus = true,
}: ComposerProps) {
  const [value, setValue] = useState("");
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const resize = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${Math.min(el.scrollHeight, MAX_HEIGHT)}px`;
  }, []);

  useEffect(resize, [value, resize]);

  function submit() {
    const query = value.trim();
    if (!query || isStreaming) return;
    setValue("");
    onSend(query);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  async function handleFiles(files: FileList | null) {
    if (!files?.length) return;
    for (const file of Array.from(files)) {
      const id = crypto.randomUUID();
      setAttachments((prev) => [
        ...prev,
        { id, name: file.name, status: "uploading" },
      ]);
      try {
        const result = await uploadDocument(file);
        setAttachments((prev) =>
          prev.map((a) =>
            a.id === id
              ? { ...a, status: "done", chunkCount: result.chunk_count }
              : a,
          ),
        );
        toast.success(`${file.name} added to knowledge base`, {
          description: `${result.chunk_count} chunks embedded — Nexus can now cite it.`,
        });
      } catch (err) {
        setAttachments((prev) =>
          prev.map((a) => (a.id === id ? { ...a, status: "error" } : a)),
        );
        toast.error(`Couldn't upload ${file.name}`, {
          description: err instanceof Error ? err.message : undefined,
        });
      }
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-4 pb-4">
      {attachments.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {attachments.map((attachment) => (
            <span
              key={attachment.id}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-md border bg-surface px-2 py-1 text-[11px]",
                attachment.status === "error" &&
                  "border-destructive/40 text-destructive",
              )}
            >
              {attachment.status === "uploading" ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <FileText className="h-3 w-3 text-muted-foreground" />
              )}
              <span className="max-w-[180px] truncate">{attachment.name}</span>
              {attachment.status === "done" && (
                <span className="text-subtle">
                  {attachment.chunkCount} chunks
                </span>
              )}
              <button
                aria-label={`Remove ${attachment.name}`}
                className="text-subtle transition-colors hover:text-foreground"
                onClick={() =>
                  setAttachments((prev) =>
                    prev.filter((a) => a.id !== attachment.id),
                  )
                }
              >
                <X className="h-3 w-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      <div className="rounded-xl border bg-surface shadow-elevated transition-shadow focus-within:border-primary/40 focus-within:shadow-glow-sm">
        <textarea
          ref={textareaRef}
          rows={1}
          value={value}
          autoFocus={autoFocus}
          onChange={(e) => setValue(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Ask anything…"
          aria-label="Message Nexus"
          className="block max-h-[220px] w-full resize-none bg-transparent px-4 pt-3.5 text-[13.5px] leading-relaxed outline-none placeholder:text-subtle focus-visible:ring-0 focus-visible:ring-offset-0"
        />
        <div className="flex items-center gap-1 px-2.5 pb-2.5 pt-1.5">
          <input
            ref={fileInputRef}
            type="file"
            accept={ACCEPTED}
            multiple
            hidden
            onChange={(e) => handleFiles(e.target.files)}
          />
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Attach documents"
                onClick={() => fileInputRef.current?.click()}
              >
                <Paperclip />
              </Button>
            </TooltipTrigger>
            <TooltipContent side="top">
              Add PDF, text, or Markdown to the knowledge base
            </TooltipContent>
          </Tooltip>
          <Tooltip>
            <TooltipTrigger asChild>
              <span>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Voice input (coming soon)"
                  disabled
                >
                  <Mic />
                </Button>
              </span>
            </TooltipTrigger>
            <TooltipContent side="top">Voice input coming soon</TooltipContent>
          </Tooltip>

          <div className="flex-1" />

          <Tooltip>
            <TooltipTrigger asChild>
              <span className="mr-1 hidden items-center gap-1.5 rounded-md border bg-background/50 px-2 py-1 text-[11px] text-muted-foreground sm:inline-flex">
                <Sparkles className="h-3 w-3 text-primary" />
                Auto agent
              </span>
            </TooltipTrigger>
            <TooltipContent side="top">
              Nexus routes each query to the best agent automatically
            </TooltipContent>
          </Tooltip>

          {isStreaming ? (
            <Button
              variant="outline"
              size="icon-sm"
              onClick={onStop}
              aria-label="Stop generating"
              className="border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive"
            >
              <Square className="fill-current" />
            </Button>
          ) : (
            <Button
              variant="gradient"
              size="icon-sm"
              onClick={submit}
              disabled={!value.trim()}
              aria-label="Send message"
            >
              <Send />
            </Button>
          )}
        </div>
      </div>

      <p className="mt-2 hidden text-center text-[11px] text-subtle sm:block">
        <Kbd>Enter</Kbd> to send · <Kbd>Shift+Enter</Kbd> for a new line
        {isStreaming && (
          <>
            {" "}
            · <Kbd>Esc</Kbd> to stop
          </>
        )}
      </p>
    </div>
  );
}
