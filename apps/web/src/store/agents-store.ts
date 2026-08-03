/**
 * Records real agent runs observed from the streaming API (meta events).
 * Powers the live agent graph and the runs history — no fabricated data.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

export type RunStatus = "running" | "completed" | "error" | "stopped";

export interface AgentRun {
  id: string;
  sessionId: string;
  query: string;
  agentName?: string;
  modelUsed?: string;
  startedAt: number;
  endedAt?: number;
  status: RunStatus;
  /** Telemetry from v2 stream events, when the backend emits it. */
  tokenCount?: number;
  toolCallCount?: number;
  reasoning?: string;
}

const MAX_RUNS = 50;

interface AgentsState {
  runs: AgentRun[];
  startRun: (run: Pick<AgentRun, "id" | "sessionId" | "query">) => void;
  setRunAgent: (id: string, agentName: string, modelUsed?: string) => void;
  endRun: (
    id: string,
    status: Exclude<RunStatus, "running">,
    telemetry?: Pick<AgentRun, "tokenCount" | "toolCallCount" | "reasoning">,
  ) => void;
  clearRuns: () => void;
}

export const useAgentsStore = create<AgentsState>()(
  persist(
    (set) => ({
      runs: [],
      startRun: (run) =>
        set((state) => ({
          runs: [
            { ...run, startedAt: Date.now(), status: "running" as const },
            ...state.runs,
          ].slice(0, MAX_RUNS),
        })),
      setRunAgent: (id, agentName, modelUsed) =>
        set((state) => ({
          runs: state.runs.map((r) =>
            r.id === id ? { ...r, agentName, modelUsed } : r,
          ),
        })),
      endRun: (id, status, telemetry) =>
        set((state) => ({
          runs: state.runs.map((r) =>
            r.id === id
              ? { ...r, status, endedAt: Date.now(), ...telemetry }
              : r,
          ),
        })),
      clearRuns: () => set({ runs: [] }),
    }),
    { name: "nexus-agent-runs" },
  ),
);
