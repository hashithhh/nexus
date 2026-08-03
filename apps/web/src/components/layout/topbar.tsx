"use client";

import { usePathname } from "next/navigation";
import { Menu, PanelLeft, PanelRight, Search } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { useUiStore } from "@/store/ui-store";

const ROUTE_TITLES: Array<[prefix: string, title: string]> = [
  ["/chat", "Chat"],
  ["/agents", "Agents"],
  ["/memory", "Memory"],
  ["/knowledge", "Knowledge"],
  ["/settings", "Settings"],
  ["/dashboard", "Home"],
];

export function Topbar() {
  const pathname = usePathname();
  const {
    toggleSidebar,
    toggleContextPanel,
    setCommandMenuOpen,
    setMobileNavOpen,
  } = useUiStore();

  const title =
    ROUTE_TITLES.find(([prefix]) => pathname.startsWith(prefix))?.[1] ??
    "Nexus";
  const isChatRoute = pathname.startsWith("/chat");

  return (
    <header className="flex h-14 shrink-0 items-center gap-2 border-b bg-background px-3 sm:px-4">
      <Button
        variant="ghost"
        size="icon-sm"
        className="md:hidden"
        onClick={() => setMobileNavOpen(true)}
        aria-label="Open navigation"
      >
        <Menu />
      </Button>

      <Tooltip>
        <TooltipTrigger asChild>
          <Button
            variant="ghost"
            size="icon-sm"
            className="hidden md:inline-flex"
            onClick={toggleSidebar}
            aria-label="Toggle sidebar"
          >
            <PanelLeft />
          </Button>
        </TooltipTrigger>
        <TooltipContent side="bottom">Toggle sidebar</TooltipContent>
      </Tooltip>

      <h1 className="min-w-0 truncate font-display text-sm font-medium">
        {title}
      </h1>

      <div className="flex-1" />

      <Button
        variant="outline"
        size="sm"
        className="gap-2 text-muted-foreground"
        onClick={() => setCommandMenuOpen(true)}
      >
        <Search />
        <span className="hidden sm:inline">Search…</span>
        <Kbd className="hidden sm:inline-flex">⌘K</Kbd>
      </Button>

      {isChatRoute && (
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon-sm"
              className="hidden lg:inline-flex"
              onClick={toggleContextPanel}
              aria-label="Toggle context panel"
            >
              <PanelRight />
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">Toggle context panel</TooltipContent>
        </Tooltip>
      )}
    </header>
  );
}
