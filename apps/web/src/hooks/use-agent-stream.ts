"use client";

import { useCallback } from "react";
import { toast } from "sonner";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";

import { streamPost } from "@/lib/api-client";
import { qk } from "@/lib/query-keys";
import {
  newMessageId,
  sessionRepo,
  type ChatSession,
  type StoredMessage,
} from "@/lib/sessions";
import { useAgentsStore } from "@/store/agents-store";
import { useAuthStore } from "@/store/auth-store";
import { useChatStore } from "@/store/chat-store";
import { queryParamsFromSettings } from "@/store/settings-store";

const HISTORY_TURNS = 20;

/**
 * The in-flight stream's abort controller lives at module scope, not in a
 * component ref. Sending the first message of a new chat navigates
 * /chat → /chat/{id}, which remounts ChatView (it is keyed by session id);
 * a component-scoped controller would be aborted by that unmount and cut
 * the response off mid-stream. Module scope lets the stream survive the
 * navigation and only stop on an explicit stop() or a new send.
 */
let activeStreamController: AbortController | null = null;
let sending = false;

// Include the first session read/write in the lock. Navigation can remount
// the composer while those requests are still in flight.
async function withSendLock(action: () => Promise<void>) {
  if (sending || useChatStore.getState().isStreaming) return;
  sending = true;
  const unsubscribe = useAuthStore.subscribe((next, previous) => {
    if (
      !next.accessToken ||
      (previous.user && previous.user.id !== next.user?.id)
    ) {
      activeStreamController?.abort();
    }
  });
  try {
    await action();
  } catch (error) {
    toast.error("Couldn't update the conversation", {
      description: error instanceof Error ? error.message : "Please try again.",
    });
  } finally {
    if (activeStreamController) {
      useChatStore.getState().reset();
      activeStreamController = null;
    }
    unsubscribe();
    sending = false;
  }
}

/**
 * Orchestrates agent response streams: persists the user message, feeds
 * SSE deltas into the transient chat store, and commits the final
 * assistant message back to the session repository.
 */
export function useAgentStream() {
  const router = useRouter();
  const queryClient = useQueryClient();

  const invalidate = useCallback(
    (sessionId: string) => {
      void queryClient.invalidateQueries({ queryKey: qk.sessions });
      void queryClient.invalidateQueries({ queryKey: qk.session(sessionId) });
    },
    [queryClient],
  );

  /** Streams one response for `query` on top of `baseMessages`. */
  const run = useCallback(
    async (
      session: ChatSession,
      query: string,
      baseMessages: StoredMessage[],
    ) => {
      const history = baseMessages
        .slice(0, -1) // everything before the user turn being answered
        .filter((m) => !m.error && !m.interrupted && m.content.trim())
        .slice(-HISTORY_TURNS)
        .map((m) => ({
          role: m.role,
          content: Array.from(m.content).slice(0, 8000).join(""),
        }));

      useChatStore.getState().start(session.id);
      const controller = new AbortController();
      activeStreamController = controller;

      const runId = crypto.randomUUID();
      useAgentsStore.getState().startRun({
        id: runId,
        sessionId: session.id,
      });

      let streamErrored = false;
      let errorText = "";
      let tokenCount: number | undefined;
      // The server's id for this turn. Every envelope carries it; the first
      // one to arrive settles it. Without this the attribution API has no key.
      let serverMessageId: string | undefined;

      try {
        await streamPost(
          "/api/v1/agents/query/stream",
          {
            query,
            session_id: session.id,
            history: history.length ? history : undefined,
            ...queryParamsFromSettings(),
          },
          (event, meta) => {
            if (!serverMessageId && meta.messageId) {
              serverMessageId = meta.messageId;
            }
            const chat = useChatStore.getState();
            switch (event.type) {
              case "delta":
                chat.appendDelta(event.text);
                break;
              case "agent_start":
                chat.setMeta({
                  agent_name: event.agent_name,
                  model_used: event.model_used,
                });
                useAgentsStore
                  .getState()
                  .setRunAgent(runId, event.agent_name, event.model_used);
                break;
              case "agent_update":
                chat.setStatusMessage(event.message);
                break;
              case "agent_finish":
                chat.setStatusMessage(undefined);
                if (event.token_count !== undefined) {
                  tokenCount = event.token_count;
                }
                break;
              case "thinking":
                chat.appendThinking(event.text);
                break;
              case "tool_call":
                chat.startToolCall({
                  id: event.id,
                  tool: event.tool,
                  agentName: event.agent_name,
                  input: event.input,
                });
                break;
              case "tool_result":
                chat.finishToolCall({
                  id: event.id,
                  tool: event.tool,
                  output: event.output,
                  isError: event.is_error,
                  durationMs: event.duration_ms,
                });
                break;
              case "source":
                chat.addSource(event.source);
                break;
              case "moderation":
                chat.setModeration(event);
                break;
              case "error":
                streamErrored = true;
                errorText = event.message;
                break;
              case "done":
                if (event.usage?.total_tokens !== undefined) {
                  tokenCount = event.usage.total_tokens;
                }
                break;
            }
          },
          controller.signal,
        );
      } catch (err) {
        if (err instanceof DOMException && err.name === "AbortError") {
          // User pressed stop — the partial response is kept below.
        } else {
          streamErrored = true;
          errorText =
            err instanceof Error
              ? err.message
              : "Request failed. Please try again.";
        }
      }

      const finalState = useChatStore.getState();
      if (finalState.sessionId !== session.id) return;
      const interrupted = controller.signal.aborted;
      const content = streamErrored
        ? errorText || "Something went wrong. Please try again."
        : finalState.streamText;

      const assistantMessage: StoredMessage = {
        id: newMessageId(),
        role: "assistant",
        content: content || (interrupted ? "Response stopped." : ""),
        agentName: finalState.agentName,
        modelUsed: finalState.modelUsed,
        error: streamErrored,
        interrupted: interrupted && !streamErrored,
        sources: finalState.sources.length ? finalState.sources : undefined,
        toolCalls: finalState.toolCalls.length
          ? finalState.toolCalls.map(
              ({ tool, agentName, input, output, isError, durationMs }) => ({
                tool,
                agentName,
                input,
                output,
                isError,
                durationMs,
              }),
            )
          : undefined,
        reasoning: finalState.thinkingText || undefined,
        // Only a completed turn has attribution measured against it.
        serverMessageId:
          streamErrored || interrupted ? undefined : serverMessageId,
        // A blocked response ends up here as `error` instead (the stream's
        // `moderation` event is immediately followed by `error`), so this
        // only ever describes the "allowed through with a caveat" case.
        flagged: !streamErrored && finalState.flagged,
        flaggedCategories: !streamErrored
          ? finalState.flaggedCategories
          : undefined,
        createdAt: Date.now(),
      };

      try {
        await sessionRepo.saveMessages(session.id, [
          ...baseMessages,
          assistantMessage,
        ]);
      } catch (error) {
        streamErrored = true;
        toast.error("Couldn't save the response", {
          description:
            error instanceof Error ? error.message : "Please try again.",
        });
      }
      useAgentsStore
        .getState()
        .endRun(
          runId,
          streamErrored ? "error" : interrupted ? "stopped" : "completed",
          {
            tokenCount,
          },
        );
      invalidate(session.id);
    },
    [invalidate],
  );

  const send = useCallback(
    async ({ sessionId, query }: { sessionId?: string; query: string }) =>
      withSendLock(async () => {
        let session: ChatSession | undefined = sessionId
          ? await sessionRepo.get(sessionId)
          : undefined;
        if (sessionId && !session)
          throw new Error("Conversation no longer available.");
        const isNew = !session;
        if (!session) session = await sessionRepo.create(query);

        const userMessage: StoredMessage = {
          id: newMessageId(),
          role: "user",
          content: query,
          createdAt: Date.now(),
        };
        const baseMessages = [...session.messages, userMessage];
        await sessionRepo.saveMessages(session.id, baseMessages);
        invalidate(session.id);
        if (isNew) router.push(`/chat/${session.id}`);

        await run(session, query, baseMessages);
      }),
    [invalidate, router, run],
  );

  /** Re-answers the last user turn, replacing the trailing assistant reply. */
  const regenerate = useCallback(
    async (sessionId: string) =>
      withSendLock(async () => {
        const session = await sessionRepo.get(sessionId);
        if (!session) return;

        const lastUserIndex = session.messages.findLastIndex(
          (m) => m.role === "user",
        );
        if (lastUserIndex === -1) return;

        const baseMessages = session.messages.slice(0, lastUserIndex + 1);
        const query = session.messages[lastUserIndex].content;
        // Keep the previous answer until the replacement is ready.
        await run(session, query, baseMessages);
      }),
    [run],
  );

  const stop = useCallback(() => {
    activeStreamController?.abort();
  }, []);

  return { send, regenerate, stop };
}
