"use client";

import { useCallback, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Panel, PanelGroup, PanelResizeHandle } from "react-resizable-panels";

import { CommandMenu } from "@/components/layout/command-menu";
import { ContextPanel } from "@/components/layout/context-panel";
import { Sidebar } from "@/components/layout/sidebar";
import { Topbar } from "@/components/layout/topbar";
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { useMounted } from "@/hooks/use-mounted";
import { useShortcut } from "@/hooks/use-shortcut";
import { qk } from "@/lib/query-keys";
import { useUiStore } from "@/store/ui-store";
import { cn } from "@/lib/utils";

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const mounted = useMounted();
  const queryClient = useQueryClient();

  // The backend owns conversations, so "reconciling" is just refetching.
  // Connectivity returning is the one moment React Query's own staleness
  // rules cannot infer, so it stays wired.
  useEffect(() => {
    const refetch = () =>
      void queryClient.invalidateQueries({ queryKey: qk.sessions });
    window.addEventListener("online", refetch);
    return () => window.removeEventListener("online", refetch);
  }, [queryClient]);
  const {
    sidebarCollapsed,
    contextPanelOpen,
    mobileNavOpen,
    setMobileNavOpen,
    toggleContextPanel,
  } = useUiStore();

  // Persisted prefs apply only after mount so SSR and first paint match.
  const collapsed = mounted && sidebarCollapsed;
  const isChatRoute = pathname.startsWith("/chat");
  const [wide, setWide] = useState(false);
  useEffect(() => {
    const screen = window.matchMedia("(min-width: 1024px)");
    const sync = () => setWide(screen.matches);
    sync();
    screen.addEventListener("change", sync);
    return () => screen.removeEventListener("change", sync);
  }, []);
  const showContextPanel = pathname.startsWith("/chat/") && wide && contextPanelOpen;

  useShortcut(
    "mod+n",
    useCallback(() => router.push("/chat"), [router]),
  );
  useShortcut(
    "]",
    useCallback(() => {
      if (isChatRoute && wide) toggleContextPanel();
    }, [isChatRoute, wide, toggleContextPanel]),
  );

  return (
    <div className="flex h-dvh overflow-hidden bg-background">
      <aside
        className={cn(
          "hidden shrink-0 border-r bg-surface transition-[width] duration-200 ease-out md:block",
          collapsed ? "w-[72px]" : "w-[264px]",
        )}
      >
        <Sidebar collapsed={collapsed} />
      </aside>

      <Sheet open={mobileNavOpen} onOpenChange={setMobileNavOpen}>
        <SheetContent side="left" className="w-[280px] p-0 [&>button]:hidden">
          <SheetTitle className="sr-only">Navigation</SheetTitle>
          <Sidebar onNavigate={() => setMobileNavOpen(false)} />
        </SheetContent>
      </Sheet>

      <div className="flex min-w-0 flex-1 flex-col">
        <Topbar />
        <div className="min-h-0 flex-1">
          {showContextPanel ? (
            <PanelGroup direction="horizontal" autoSaveId="nexus-context">
              <Panel defaultSize={73} minSize={45}>
                <main className="h-full overflow-hidden">{children}</main>
              </Panel>
              <PanelResizeHandle className="w-px bg-border transition-colors hover:bg-primary/50 data-[resize-handle-active]:bg-primary" />
              <Panel
                defaultSize={27}
                minSize={18}
                maxSize={40}
                className="hidden lg:block"
              >
                <ContextPanel />
              </Panel>
            </PanelGroup>
          ) : (
            <main className="h-full overflow-y-auto">{children}</main>
          )}
        </div>
      </div>

      <CommandMenu />
    </div>
  );
}
