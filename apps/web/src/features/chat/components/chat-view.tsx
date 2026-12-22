"use client";

import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUpRight,
  BookOpen,
  FileSearch,
  Files,
  ListChecks,
  Loader2,
  MessageSquarePlus,
  PenLine,
} from "lucide-react";
import Link from "next/link";
import { toast } from "sonner";

import { NexusMark } from "@/components/brand/nexus-logo";
import { ChunkInspector } from "@/components/shared/chunk-inspector";
import { EmptyState } from "@/components/shared/empty-state";
import { Button } from "@/components/ui/button";
import { Composer } from "@/features/chat/components/composer";
import { MessageList } from "@/features/chat/components/message-list";
import type { SourceRef } from "@/lib/api-client";
import { listDocuments } from "@/lib/documents-api";
import { qk } from "@/lib/query-keys";
import { addSampleDocuments, SAMPLE_QUESTION } from "@/lib/sample-documents";
import { sessionRepo } from "@/lib/sessions";
import { useAgentStream } from "@/hooks/use-agent-stream";
import { useShortcut } from "@/hooks/use-shortcut";
import { useChatStore } from "@/store/chat-store";

const SUGGESTIONS = [
  {
    icon: FileSearch,
    title: "Compare sources",
    prompt:
      "Compare the evidence in my documents and flag any conflicting claims.",
    color: "text-violet-400",
  },
  {
    icon: BookOpen,
    title: "Explain a concept",
    prompt: "Explain retrieval-augmented generation with an example.",
    color: "text-sky-400",
  },
  {
    icon: PenLine,
    title: "Plan a study",
    prompt: "Design a study to test how retrieval quality affects AI answers.",
    color: "text-emerald-400",
  },
  {
    icon: ListChecks,
    title: "Check the evidence",
    prompt: "Which passages in my documents support the main conclusion?",
    color: "text-amber-400",
  },
];

function ResearchMark() {
  return (
    <div aria-hidden className="relative grid h-28 w-full place-items-center">
      <svg
        viewBox="0 0 420 120"
        className="absolute h-full max-w-full text-primary"
        fill="none"
      >
        <defs>
          <linearGradient id="nx-orbit" x2="1" y2="0">
            <stop stopColor="currentColor" stopOpacity="0" />
            <stop offset=".32" stopColor="currentColor" />
            <stop offset=".68" stopColor="#38bdf8" />
            <stop offset="1" stopColor="#38bdf8" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[-1, 1].map((side) => (
          <g key={side} transform={`translate(210 60) scale(${side} 1)`}>
            {[0, 1, 2, 3, 4, 5, 6, 7, 8].map((i) => (
              <path
                key={i}
                d={`M-210 ${i * 3 - 12} C-128 ${i * 9 - 36} -119 ${65 - i * 14} -43 ${i * 3 - 12}`}
                stroke="url(#nx-orbit)"
                opacity={0.25 + i * 0.045}
              />
            ))}
            <circle
              cx="-97"
              cy={side * 13}
              r="2.5"
              fill={side === 1 ? "#a78bfa" : "#38bdf8"}
            />
          </g>
        ))}
        <circle cx="210" cy="60" r="43" stroke="url(#nx-orbit)" opacity=".8" />
        <circle
          cx="210"
          cy="60"
          r="51"
          stroke="url(#nx-orbit)"
          strokeDasharray="2 5"
          opacity=".45"
        />
      </svg>
      <NexusMark
        className="h-12 w-12 drop-shadow-[0_0_22px_rgba(139,92,246,0.65)]"
        gradientId="nx-hero"
      />
    </div>
  );
}

/** A new account has nothing to ask about, so offer two documents that disagree. */
function SampleStart({ onReady }: { onReady: (query: string) => void }) {
  const queryClient = useQueryClient();
  const { data: documents } = useQuery({
    queryKey: qk.documents,
    queryFn: listDocuments,
  });
  const samples = useMutation({
    mutationFn: addSampleDocuments,
    onSuccess: () => onReady(SAMPLE_QUESTION),
    onError: () => toast.error("Couldn't add the sample documents. Try again."),
    onSettled: () =>
      void queryClient.invalidateQueries({ queryKey: qk.documents }),
  });
  // Stay mounted while uploading, even once the first document is listed.
  if (documents?.length !== 0 && !samples.isPending) return null;

  return (
    <div className="mx-4 mb-4 flex flex-col gap-3 rounded-xl border bg-surface/60 p-4 sm:flex-row sm:items-center">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">You have no documents yet</p>
        <p className="mt-0.5 text-[13px] leading-5 text-muted-foreground">
          Add two short sample PDFs that disagree with each other, and ask
          about them.{" "}
          <Link href="/knowledge" className="text-primary hover:underline">
            Upload your own
          </Link>
        </p>
      </div>
      <Button
        variant="gradient"
        disabled={samples.isPending}
        onClick={() => samples.mutate()}
      >
        {samples.isPending ? <Loader2 className="animate-spin" /> : <Files />}
        {samples.isPending ? "Adding documents…" : "Try the samples"}
      </Button>
    </div>
  );
}

export function ChatView({ sessionId }: { sessionId?: string }) {
  const { send, regenerate, stop } = useAgentStream();
  const isStreaming = useChatStore((s) => s.isStreaming);
  const [inspecting, setInspecting] = useState<{
    documentId: string;
    chunkId?: string;
  } | null>(null);

  const {
    data: session,
    isLoading,
    isError,
    refetch,
  } = useQuery({
    queryKey: qk.session(sessionId ?? "none"),
    queryFn: () => sessionRepo.get(sessionId!).then((s) => s ?? null),
    enabled: !!sessionId,
  });

  useShortcut(
    "escape",
    useCallback(() => {
      if (isStreaming) stop();
    }, [isStreaming, stop]),
  );

  const handleSend = useCallback(
    (query: string) => void send({ sessionId, query }),
    [send, sessionId],
  );
  const handleRegenerate = useCallback(() => {
    if (sessionId) void regenerate(sessionId);
  }, [regenerate, sessionId]);

  // Citation / source card click: documents open the chunk inspector,
  // web references open in a new tab.
  const handleOpenSource = useCallback((source: SourceRef) => {
    if (source.document_id) {
      setInspecting({
        documentId: source.document_id,
        chunkId: source.chunk_id,
      });
    } else if (source.url) {
      window.open(source.url, "_blank", "noopener,noreferrer");
    }
  }, []);

  if (sessionId && isLoading) {
    return (
      <div
        role="status"
        className="grid h-full place-items-center text-sm text-muted-foreground"
      >
        Loading conversation…
      </div>
    );
  }
  if (sessionId && isError && !session) {
    return (
      <div className="grid h-full place-items-center">
        <EmptyState
          icon={MessageSquarePlus}
          title="Couldn't load this conversation"
          description="Check your connection and try again."
          action={<Button onClick={() => void refetch()}>Retry</Button>}
        />
      </div>
    );
  }

  // Session id present but nothing stored under it — stale or foreign link.
  if (sessionId && !isLoading && session === null) {
    return (
      <div className="flex h-full items-center justify-center">
        <EmptyState
          icon={MessageSquarePlus}
          title="Conversation not found"
          description="It may have been deleted or shared with a different account."
          action={
            <Button variant="gradient" size="sm" asChild>
              <Link href="/chat">Start a new chat</Link>
            </Button>
          }
        />
      </div>
    );
  }

  const messages = session?.messages ?? [];
  const hasContent = !!sessionId && (messages.length > 0 || isStreaming);

  return (
    <div className="flex h-full flex-col">
      {hasContent ? (
        <div className="relative min-h-0 flex-1">
          <MessageList
            sessionId={sessionId!}
            messages={messages}
            onRegenerate={handleRegenerate}
            onOpenSource={handleOpenSource}
          />
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto bg-glow">
          <div className="mx-auto my-auto w-full max-w-3xl py-6 sm:py-10">
            <div className="mb-7 px-5 text-center">
              <ResearchMark />
              <h2 className="mt-3 font-display text-[28px] font-semibold leading-tight tracking-[-0.04em] sm:text-[38px]">
                How can Nexus help today?
              </h2>
              <p className="mx-auto mt-3 max-w-xl text-sm leading-6 text-muted-foreground">
                Ask about your documents and check the evidence behind each
                claim.
              </p>
            </div>
            {!isStreaming && <SampleStart onReady={handleSend} />}
            <Composer
              isStreaming={isStreaming}
              onSend={handleSend}
              onStop={stop}
            />
            <div className="mx-auto mt-3 grid grid-cols-2 gap-2 px-4 sm:grid-cols-4">
              {SUGGESTIONS.map(({ icon: Icon, title, prompt, color }) => (
                <button
                  key={title}
                  disabled={isStreaming}
                  onClick={() => handleSend(prompt)}
                  className="group flex flex-col rounded-xl border bg-surface/50 p-3.5 text-left transition-colors hover:border-primary/50 hover:bg-surface focus-visible:ring-2 focus-visible:ring-ring"
                >
                  <div className="mb-3 flex w-full items-center justify-between">
                    <Icon className={`h-[18px] w-[18px] ${color}`} />
                    <ArrowUpRight className="h-4 w-4 text-muted-foreground/60 transition-colors group-hover:text-foreground" />
                  </div>
                  <span className="block text-[13px] font-medium">{title}</span>
                  <span className="mt-1 hidden text-xs leading-5 text-muted-foreground sm:block">
                    {prompt}
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {hasContent && (
        <Composer isStreaming={isStreaming} onSend={handleSend} onStop={stop} />
      )}

      <ChunkInspector
        documentId={inspecting?.documentId ?? null}
        highlightChunkId={inspecting?.chunkId}
        onClose={() => setInspecting(null)}
      />
    </div>
  );
}
