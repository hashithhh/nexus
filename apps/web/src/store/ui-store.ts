/**
 * Zustand UI store — client-only workspace chrome state.
 * Sidebar/panel preferences persist across sessions; transient
 * state (command menu, mobile nav) does not.
 */
import { create } from "zustand";
import { persist } from "zustand/middleware";

interface UiState {
  sidebarCollapsed: boolean;
  contextPanelOpen: boolean;
  commandMenuOpen: boolean;
  mobileNavOpen: boolean;

  toggleSidebar: () => void;
  toggleContextPanel: () => void;
  setCommandMenuOpen: (open: boolean) => void;
  setMobileNavOpen: (open: boolean) => void;
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      sidebarCollapsed: false,
      contextPanelOpen: true,
      commandMenuOpen: false,
      mobileNavOpen: false,

      toggleSidebar: () =>
        set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      toggleContextPanel: () =>
        set((s) => ({ contextPanelOpen: !s.contextPanelOpen })),
      setCommandMenuOpen: (open) => set({ commandMenuOpen: open }),
      setMobileNavOpen: (open) => set({ mobileNavOpen: open }),
    }),
    {
      name: "nexus-ui",
      partialize: (s) => ({
        sidebarCollapsed: s.sidebarCollapsed,
        contextPanelOpen: s.contextPanelOpen,
      }),
    },
  ),
);
