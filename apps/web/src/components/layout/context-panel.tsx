"use client";

import { useMemo, useState } from "react";
import { usePathname } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { Brain, FileText, Network, X } from "lucide-react";

import { ChunkInspector } from "@/components/shared/chunk-inspector";
import { EmptyState } from "@/components/shared/empty-state";
import { SimilarityBar } from "@/components/shared/similarity-bar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  sourceIcon,
  sourceLabel,
} from "@/features/chat/components/sources";
import { ToolCardList } from "@/features/chat/components/tool-card";
import type { SourceRef } from "@/lib/api-client";
import { qk } from "@/lib/query-keys";
import { sessionRepo } from "@/lib/sessions";
import { useAgentsStore } from "@/store/agents-store";
import { useChatStore } from "@/store/chat-store";
import { useUiStore } from "@/store/ui-store";

function SourceList({
  sources,
  onOpen,
}: {
  sources: SourceRef[];
  onOpen: (source: SourceRef) => void;
}) {
  return (
    <div className="space-y-2 p-4">
      {sources.map((source, i) => {
        const Icon = sourceIcon(source);
        return (
          <button
            key={source.chunk_id ?? source.url ?? i}
            onClick={() => onOpen(source)}
            className="block w-full rounded-lg border bg-background/40 p-3 text-left transition-colors hover:border-nexus-cyan/40"
          >
            <div className="flex items-center gap-2">
              <span className="font-mono text-[10px] text-nexus-cyan">
                {source.index ?? i + 1}
              </span>
              <Icon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate text-[12px] font-medium">
                {sourceLabel(source)}
              </span>
            </div>
            {source.text && (
              <p className="mt-1.5 line-clamp-3 text-[11.5px] leading-relaxed text-muted-foreground">
                {source.text}
              </p>
            )}
            {typeof source.score === "number" && (
              <SimilarityBar score={source.score} className="mt-2" />
            )}
          </button>
        );
      })}
    </div>
  );
}

export function ContextPanel() {
  const { toggleContextPanel } = useUiStore();
  const pathname = usePathname();
  const sessionId = pathname.startsWith("/chat/")
    ? pathname.split("/")[2]
    : undefined;

  const [inspecting, setInspecting] = useState<{
    documentId: string;
    chunkId?: string;
  } | null>(null);

  const isStreamingHere = useChatStore(
    (s) => s.isStreaming && s.sessionId === sessionId,
  );
  const liveSources = useChatStore((s) => s.sources);
  const liveToolCalls = useChatStore((s) => s.toolCalls);
  const liveAgent = useChatStore((s) => s.agentName);
  const liveThinking = useChatStore((s) => s.thinkingText);

  const { data: session } = useQuery({
    queryKey: qk.session(sessionId ?? "none"),
    queryFn: () => sessionRepo.get(sessionId!).then((s) => s ?? null),
    enabled: !!sessionId,
  });

  const lastRun = useAgentsStore((s) =>
    sessionId ? s.runs.find((r) => r.sessionId === sessionId) : undefined,
  );

  // While streaming show live data; afterwards, the latest answer's data.
  const lastAssistant = useMemo(
    () =>
      session?.messages
        .slice()
        .reverse()
        .find((m) => m.role === "assistant" && !m.error),
    [session],
  );

  const sources = isStreamingHere
    ? liveSources
    : (lastAssistant?.sources ?? []);
  const documentSources = sources.filter((s) => s.kind !== "memory");
  const memorySources = sources.filter((s) => s.kind === "memory");
  const toolCalls = isStreamingHere
    ? liveToolCalls
    : (lastAssistant?.toolCalls ?? []).map((call) => ({
        ...call,
        status: call.isError ? ("error" as const) : ("done" as const),
      }));

  function openSource(source: SourceRef) {
    if (source.document_id) {
      setInspecting({
        documentId: source.document_id,
        chunkId: source.chunk_id,
      });
    } else if (source.url) {
      window.open(source.url, "_blank", "noopener,noreferrer");
    }
  }

  return (
    <aside
      className="flex h-full flex-col border-l bg-surface"
      aria-label="Context"
    >
      <div className="flex h-14 shrink-0 items-center justify-between border-b px-4">
        <span className="font-display text-sm font-medium">Context</span>
        <Button
          variant="ghost"
          size="icon-xs"
          onClick={toggleContextPanel}
          aria-label="Close context panel"
        >
          <X />
        </Button>
      </div>

      <Tabs defaultValue="sources" className="flex min-h-0 flex-1 flex-col">
        <div className="shrink-0 px-4 pt-3">
          <TabsList className="w-full">
            <TabsTrigger value="sources" className="flex-1">
              Sources
              {documentSources.length > 0 && (
                <span className="font-mono text-[9px] text-nexus-cyan">
                  {documentSources.length}
                </span>
              )}
            </TabsTrigger>
            <TabsTrigger value="memory" className="flex-1">
              Memory
            </TabsTrigger>
            <TabsTrigger value="agents" className="flex-1">
              Agents
            </TabsTrigger>
          </TabsList>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto">
          <TabsContent value="sources" className="mt-0 h-full">
            {documentSources.length > 0 ? (
              <SourceList sources={documentSources} onOpen={openSource} />
            ) : (
              <EmptyState
                icon={FileText}
                title="No sources yet"
                description="Documents retrieved to ground an answer will appear here with similarity scores."
              />
            )}
          </TabsContent>

          <TabsContent value="memory" className="mt-0 h-full">
            {memorySources.length > 0 ? (
              <SourceList sources={memorySources} onOpen={openSource} />
            ) : (
              <EmptyState
                icon={Brain}
                title="No memories used"
                description="Memories recalled for the current conversation will appear here."
              />
            )}
          </TabsContent>

          <TabsContent value="agents" className="mt-0 h-full">
            {isStreamingHere || toolCalls.length > 0 || lastRun ? (
              <div className="space-y-4 p-4">
                {(isStreamingHere ? liveAgent : lastRun?.agentName) && (
                  <div className="flex items-center gap-2">
                    <span
                      className={
                        isStreamingHere
                          ? "h-2 w-2 animate-pulse rounded-full bg-nexus-cyan"
                          : "h-2 w-2 rounded-full bg-success"
                      }
                      aria-hidden
                    />
                    <Badge variant="primary">
                      {isStreamingHere ? liveAgent : lastRun?.agentName}
                    </Badge>
                    {!isStreamingHere && lastRun?.modelUsed && (
                      <span className="font-mono text-[10px] text-subtle">
                        {lastRun.modelUsed}
                      </span>
                    )}
                  </div>
                )}
                {isStreamingHere && liveThinking && (
                  <p className="line-clamp-6 border-l-2 border-nexus-violet/40 pl-2.5 text-[11.5px] italic leading-relaxed text-muted-foreground">
                    {liveThinking}
                  </p>
                )}
                {toolCalls.length > 0 && <ToolCardList calls={toolCalls} />}
                {!isStreamingHere && lastRun && (
                  <div className="space-y-1 border-t pt-3 text-[11px] text-subtle">
                    {lastRun.endedAt && (
                      <p>
                        Duration:{" "}
                        <span className="font-mono tabular-nums">
                          {((lastRun.endedAt - lastRun.startedAt) / 1000).toFixed(1)}s
                        </span>
                      </p>
                    )}
                    {lastRun.tokenCount !== undefined && (
                      <p>
                        Tokens:{" "}
                        <span className="font-mono tabular-nums">
                          {lastRun.tokenCount}
                        </span>
                      </p>
                    )}
                  </div>
                )}
              </div>
            ) : (
              <EmptyState
                icon={Network}
                title="No agent activity"
                description="Live agent execution for the current response will appear here."
              />
            )}
          </TabsContent>
        </div>
      </Tabs>

      <ChunkInspector
        documentId={inspecting?.documentId ?? null}
        highlightChunkId={inspecting?.chunkId}
        onClose={() => setInspecting(null)}
      />
    </aside>
  );
}
