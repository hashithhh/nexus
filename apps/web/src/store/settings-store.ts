/**
 * User preferences applied to agent queries. The backend accepts
 * model / temperature / max_tokens on AgentQueryRequest; empty values
 * fall back to backend defaults.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

interface SettingsState {
  model: string;
  temperature: number | null;
  maxTokens: number | null;

  setModel: (model: string) => void;
  setTemperature: (value: number | null) => void;
  setMaxTokens: (value: number | null) => void;
}

export const useSettingsStore = create<SettingsState>()(
  persist(
    (set) => ({
      model: "",
      temperature: null,
      maxTokens: null,

      setModel: (model) => set({ model }),
      setTemperature: (temperature) => set({ temperature }),
      setMaxTokens: (maxTokens) => set({ maxTokens }),
    }),
    { name: "nexus-settings" },
  ),
);

export function queryParamsFromSettings(): {
  model?: string;
  temperature?: number;
  max_tokens?: number;
} {
  const { model, temperature, maxTokens } = useSettingsStore.getState();
  return {
    ...(model.trim() ? { model: model.trim() } : {}),
    ...(temperature !== null ? { temperature } : {}),
    ...(maxTokens !== null ? { max_tokens: maxTokens } : {}),
  };
}
