"use client";

import { NexusMark } from "@/components/brand/nexus-logo";
import { Badge } from "@/components/ui/badge";
import { Markdown } from "@/features/chat/components/markdown";
import { ReasoningDisclosure } from "@/features/chat/components/reasoning";
import { SourceCards } from "@/features/chat/components/sources";
import { ToolCardList } from "@/features/chat/components/tool-card";
import type { SourceRef } from "@/lib/api-client";
import { useChatStore } from "@/store/chat-store";

export function StreamingMessage({
  onOpenSource,
}: {
  onOpenSource?: (source: SourceRef) => void;
}) {
  const streamText = useChatStore((s) => s.streamText);
  const thinkingText = useChatStore((s) => s.thinkingText);
  const statusMessage = useChatStore((s) => s.statusMessage);
  const agentName = useChatStore((s) => s.agentName);
  const modelUsed = useChatStore((s) => s.modelUsed);
  const toolCalls = useChatStore((s) => s.toolCalls);
  const sources = useChatStore((s) => s.sources);

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-3">
      <div className="flex gap-3">
        <NexusMark
          className="mt-1 h-6 w-6 animate-pulse-glow"
          gradientId="nx-stream"
        />
        <div className="min-w-0 flex-1">
          <div className="mb-1.5 flex flex-wrap items-center gap-2">
            {agentName ? (
              <>
                <Badge variant="primary">{agentName}</Badge>
                {modelUsed && (
                  <span className="font-mono text-[11px] text-subtle">
                    {modelUsed}
                  </span>
                )}
              </>
            ) : (
              <span role="status" className="text-[12px] text-muted-foreground">
                Routing to the best agent…
              </span>
            )}
            {statusMessage && (
              <span role="status" className="text-[11px] text-nexus-cyan">
                {statusMessage}
              </span>
            )}
          </div>

          {thinkingText && <ReasoningDisclosure text={thinkingText} live />}

          <ToolCardList calls={toolCalls} />

          {streamText ? (
            <div>
              <Markdown
                content={streamText}
                streaming
                sources={sources}
                onOpenSource={onOpenSource}
              />
              <span
                aria-hidden
                className="ml-0.5 inline-block h-4 w-[7px] translate-y-0.5 animate-caret-blink rounded-[1px] bg-gradient-nexus"
              />
            </div>
          ) : toolCalls.length === 0 && !thinkingText ? (
            <div className="flex items-center gap-1.5 py-1" aria-hidden>
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary [animation-delay:0ms]" />
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary/70 [animation-delay:150ms]" />
              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-primary/40 [animation-delay:300ms]" />
            </div>
          ) : null}

          {sources.length > 0 && (
            <SourceCards sources={sources} onOpen={onOpenSource} compact />
          )}
        </div>
      </div>
    </div>
  );
}
