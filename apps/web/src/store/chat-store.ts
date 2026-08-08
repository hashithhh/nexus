/**
 * Transient streaming state for the active chat response. Committed to
 * the session repository (and React Query cache) when the stream ends,
 * then cleared — the repository is the single source of truth afterwards.
 */
import { create } from "zustand";

import type { SourceRef } from "@/lib/api-client";

export interface ActiveToolCall {
  id: string;
  tool: string;
  agentName?: string;
  input?: unknown;
  output?: unknown;
  isError?: boolean;
  status: "running" | "done" | "error";
  durationMs?: number;
}

interface ChatStreamState {
  sessionId: string | null;
  isStreaming: boolean;
  streamText: string;
  thinkingText: string;
  statusMessage?: string;
  agentName?: string;
  modelUsed?: string;
  toolCalls: ActiveToolCall[];
  sources: SourceRef[];
  /** Content-safety flag (Phase 9) — set when a `moderation` event arrives. */
  flagged: boolean;
  flaggedCategories: string[];

  start: (sessionId: string) => void;
  setMeta: (meta: { agent_name: string; model_used?: string }) => void;
  setStatusMessage: (message?: string) => void;
  appendDelta: (text: string) => void;
  appendThinking: (text: string) => void;
  setModeration: (moderation: { action: "flagged" | "blocked"; categories: string[] }) => void;
  startToolCall: (call: {
    id?: string;
    tool: string;
    agentName?: string;
    input?: unknown;
  }) => void;
  finishToolCall: (result: {
    id?: string;
    tool?: string;
    output?: unknown;
    isError?: boolean;
    durationMs?: number;
  }) => void;
  addSource: (source: SourceRef) => void;
  reset: () => void;
}

const initial = {
  sessionId: null,
  isStreaming: false,
  streamText: "",
  thinkingText: "",
  statusMessage: undefined,
  agentName: undefined,
  modelUsed: undefined,
  toolCalls: [] as ActiveToolCall[],
  sources: [] as SourceRef[],
  flagged: false,
  flaggedCategories: [] as string[],
};

export const useChatStore = create<ChatStreamState>((set) => ({
  ...initial,

  start: (sessionId) => set({ ...initial, sessionId, isStreaming: true }),

  setMeta: (meta) =>
    set({ agentName: meta.agent_name, modelUsed: meta.model_used }),

  setStatusMessage: (message) => set({ statusMessage: message }),

  appendDelta: (text) =>
    set((state) => ({ streamText: state.streamText + text })),

  appendThinking: (text) =>
    set((state) => ({ thinkingText: state.thinkingText + text })),

  setModeration: (moderation) =>
    set({ flagged: true, flaggedCategories: moderation.categories }),

  startToolCall: (call) =>
    set((state) => ({
      toolCalls: [
        ...state.toolCalls,
        {
          id: call.id ?? crypto.randomUUID(),
          tool: call.tool,
          agentName: call.agentName,
          input: call.input,
          status: "running" as const,
        },
      ],
    })),

  finishToolCall: (result) =>
    set((state) => {
      // Match by id when provided, else the oldest still-running call
      // (optionally narrowed by tool name).
      const index = result.id
        ? state.toolCalls.findIndex((c) => c.id === result.id)
        : state.toolCalls.findIndex(
            (c) =>
              c.status === "running" &&
              (!result.tool || c.tool === result.tool),
          );
      if (index === -1) return state;
      const toolCalls = [...state.toolCalls];
      toolCalls[index] = {
        ...toolCalls[index],
        output: result.output,
        isError: result.isError,
        durationMs: result.durationMs,
        status: result.isError ? "error" : "done",
      };
      return { toolCalls };
    }),

  addSource: (source) =>
    set((state) => {
      // De-dupe by chunk/document/url identity.
      const key = source.chunk_id ?? source.url ?? source.document_id;
      if (
        key &&
        state.sources.some(
          (s) => (s.chunk_id ?? s.url ?? s.document_id) === key,
        )
      ) {
        return state;
      }
      return {
        sources: [
          ...state.sources,
          { index: source.index ?? state.sources.length + 1, ...source },
        ],
      };
    }),

  reset: () => set(initial),
}));
