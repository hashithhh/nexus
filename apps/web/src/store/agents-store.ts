// Transient timing and usage for the chat context panel.
import { create } from "zustand";

export type RunStatus = "running" | "completed" | "error" | "stopped";

export interface AgentRun {
  id: string;
  sessionId: string;

  agentName?: string;
  modelUsed?: string;
  startedAt: number;
  endedAt?: number;
  status: RunStatus;
  /** Telemetry from v2 stream events, when the backend emits it. */
  tokenCount?: number;
}

const MAX_RUNS = 50;

interface AgentsState {
  runs: AgentRun[];
  startRun: (run: Pick<AgentRun, "id" | "sessionId">) => void;
  setRunAgent: (id: string, agentName: string, modelUsed?: string) => void;
  endRun: (
    id: string,
    status: Exclude<RunStatus, "running">,
    telemetry?: Pick<AgentRun, "tokenCount">,
  ) => void;
  clearRuns: () => void;
}

export const useAgentsStore = create<AgentsState>()((set) => ({
  runs: [],
  startRun: (run) =>
    set((state) => ({
      runs: [
        { ...run, startedAt: Date.now(), status: "running" as const },
        ...state.runs.filter((r) => r.sessionId !== run.sessionId),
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
        r.id === id ? { ...r, status, endedAt: Date.now(), ...telemetry } : r,
      ),
    })),
  clearRuns: () => set({ runs: [] }),
}));
