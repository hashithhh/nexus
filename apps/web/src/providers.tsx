"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "framer-motion";
import { ThemeProvider } from "next-themes";
import { useEffect, useState, type ReactNode } from "react";

import { useAuthStore } from "@/store/auth-store";
import { useAgentsStore } from "@/store/agents-store";
import { useChatStore } from "@/store/chat-store";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";

export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30 * 1000,
            retry: 1,
          },
        },
      }),
  );

  useEffect(
    () =>
      useAuthStore.subscribe((next, previous) => {
        if (
          next.accessToken &&
          (!previous.user || next.user?.id === previous.user.id)
        )
          return;
        queryClient.clear();
        useAgentsStore.getState().clearRuns();
        useChatStore.getState().reset();
      }),
    [queryClient],
  );

  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="dark"
      // Must be declared explicitly: next-themes only knows light/dark by
      // default and would silently ignore the `black` class.
      themes={["dark", "black", "light", "system"]}
      enableSystem
      disableTransitionOnChange
    >
      <QueryClientProvider client={queryClient}>
        <MotionConfig reducedMotion="user">
          <TooltipProvider delayDuration={200}>{children}</TooltipProvider>
        </MotionConfig>
        <Toaster />
      </QueryClientProvider>
    </ThemeProvider>
  );
}
