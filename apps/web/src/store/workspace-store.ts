/** Active-workspace selection — Phase 5 collaboration. */

import { create } from "zustand";
import { persist } from "zustand/middleware";

interface WorkspaceState {
  /** Currently selected workspace id, or null for "personal" mode. */
  activeWorkspaceId: string | null;
  setActiveWorkspace: (id: string | null) => void;
}

export const useWorkspaceStore = create<WorkspaceState>()(
  persist(
    (set) => ({
      activeWorkspaceId: null,
      setActiveWorkspace: (id) => set({ activeWorkspaceId: id }),
    }),
    { name: "nexus-workspace" },
  ),
);
