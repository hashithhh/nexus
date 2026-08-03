"use client";

import { useCallback, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { MessageSquarePlus } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { NexusMark } from "@/components/brand/nexus-logo";
import { ChunkInspector } from "@/components/shared/chunk-inspector";
import { EmptyState } from "@/components/shared/empty-state";
import { Button } from "@/components/ui/button";
import { Composer } from "@/features/chat/components/composer";
import { MessageList } from "@/features/chat/components/message-list";
import type { SourceRef } from "@/lib/api-client";
import { qk } from "@/lib/query-keys";
import { sessionRepo } from "@/lib/sessions";
import { useAgentStream } from "@/hooks/use-agent-stream";
import { useShortcut } from "@/hooks/use-shortcut";
import { useChatStore } from "@/store/chat-store";

const SUGGESTIONS = [
  "Summarize the latest research on multi-agent memory systems",
  "Explain retrieval-augmented generation to a product manager",
  "Draft a research plan for evaluating agent reasoning",
  "What do you remember about me?",
];

export function ChatView({ sessionId }: { sessionId?: string }) {
  const router = useRouter();
  const { send, regenerate, stop } = useAgentStream();
  const isStreaming = useChatStore((s) => s.isStreaming);
  const [inspecting, setInspecting] = useState<{
    documentId: string;
    chunkId?: string;
  } | null>(null);

  const { data: session, isLoading } = useQuery({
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
  // web references open in a new tab, memories jump to the dashboard.
  const handleOpenSource = useCallback(
    (source: SourceRef) => {
      if (source.document_id) {
        setInspecting({
          documentId: source.document_id,
          chunkId: source.chunk_id,
        });
      } else if (source.url) {
        window.open(source.url, "_blank", "noopener,noreferrer");
      } else if (source.kind === "memory") {
        router.push("/memory");
      }
    },
    [router],
  );

  // Session id present but nothing stored under it — stale or foreign link.
  if (sessionId && !isLoading && session === null) {
    return (
      <div className="flex h-full items-center justify-center">
        <EmptyState
          icon={MessageSquarePlus}
          title="Conversation not found"
          description="It may have been deleted on this device. Conversations are stored locally for now."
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
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-y-auto bg-glow">
          <div className="mx-auto w-full max-w-2xl px-4 py-8">
            <div className="flex flex-col items-center gap-3 text-center">
              <NexusMark className="h-12 w-12" gradientId="nx-hero" />
              <h2 className="font-display text-2xl font-semibold tracking-tight">
                How can Nexus help today?
              </h2>
              <p className="max-w-md text-[13px] text-muted-foreground">
                Queries are routed to the best agent, grounded in your
                knowledge base, with your memories as context.
              </p>
            </div>
            <div className="mt-8 grid gap-2 sm:grid-cols-2">
              {SUGGESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  onClick={() => handleSend(suggestion)}
                  className="rounded-lg border bg-surface/60 px-3.5 py-3 text-left text-[13px] leading-snug text-muted-foreground transition-all duration-150 hover:border-primary/40 hover:bg-surface hover:text-foreground"
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      <div className="shrink-0">
        <Composer
          isStreaming={isStreaming}
          onSend={handleSend}
          onStop={stop}
        />
      </div>

      <ChunkInspector
        documentId={inspecting?.documentId ?? null}
        highlightChunkId={inspecting?.chunkId}
        onClose={() => setInspecting(null)}
      />
    </div>
  );
}
