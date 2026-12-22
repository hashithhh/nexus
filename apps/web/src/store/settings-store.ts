/**
 * User preferences applied to agent queries. The backend accepts
 * temperature / max_tokens on AgentQueryRequest; empty values
 * fall back to backend defaults.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

interface SettingsState {
  temperature: number | null;
  maxTokens: number | null;

  setTemperature: (value: number | null) => void;
  setMaxTokens: (value: number | null) => void;
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set) => ({
      temperature: null,
      maxTokens: null,

      setTemperature: (temperature) => set({ temperature }),
      setMaxTokens: (maxTokens) => set({ maxTokens }),
    }),
    { name: "nexus-settings" },
  ),
);

export function queryParamsFromSettings(): {
  temperature?: number;
  max_tokens?: number;
} {
  const { temperature, maxTokens } = useSettingsStore.getState();
  return {
    ...(temperature !== null ? { temperature } : {}),
    ...(maxTokens !== null ? { max_tokens: maxTokens } : {}),
  };
}
