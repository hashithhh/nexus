"use client";

import { useCallback } from "react";
import { useRouter } from "next/navigation";
import {
  Brain,
  Library,
  LogOut,
  MessageSquare,
  Moon,
  Network,
  PanelLeft,
  Plus,
  Settings,
  Sun,
} from "lucide-react";
import { useTheme } from "next-themes";

import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { useShortcut } from "@/hooks/use-shortcut";
import { useAuthStore } from "@/store/auth-store";
import { useUiStore } from "@/store/ui-store";

const NAV_COMMANDS = [
  { href: "/chat", label: "Go to Chat", icon: MessageSquare },
  { href: "/agents", label: "Go to Agents", icon: Network },
  { href: "/memory", label: "Go to Memory", icon: Brain },
  { href: "/knowledge", label: "Go to Knowledge", icon: Library },
  { href: "/settings", label: "Go to Settings", icon: Settings },
];

export function CommandMenu() {
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const logout = useAuthStore((s) => s.logout);
  const { commandMenuOpen, setCommandMenuOpen, toggleSidebar } = useUiStore();

  useShortcut(
    "mod+k",
    useCallback(
      () => setCommandMenuOpen(!useUiStore.getState().commandMenuOpen),
      [setCommandMenuOpen],
    ),
  );

  const run = useCallback(
    (action: () => void) => {
      setCommandMenuOpen(false);
      action();
    },
    [setCommandMenuOpen],
  );

  return (
    <CommandDialog open={commandMenuOpen} onOpenChange={setCommandMenuOpen}>
      <CommandInput placeholder="Type a command or search…" />
      <CommandList>
        <CommandEmpty>No results found.</CommandEmpty>
        <CommandGroup heading="Actions">
          <CommandItem onSelect={() => run(() => router.push("/chat"))}>
            <Plus />
            New chat
            <CommandShortcut>⌘N</CommandShortcut>
          </CommandItem>
          <CommandItem onSelect={() => run(toggleSidebar)}>
            <PanelLeft />
            Toggle sidebar
          </CommandItem>
          <CommandItem
            onSelect={() =>
              run(() => setTheme(theme === "dark" ? "light" : "dark"))
            }
          >
            {theme === "dark" ? <Sun /> : <Moon />}
            Switch to {theme === "dark" ? "light" : "dark"} theme
          </CommandItem>
        </CommandGroup>
        <CommandSeparator />
        <CommandGroup heading="Navigate">
          {NAV_COMMANDS.map((command) => (
            <CommandItem
              key={command.href}
              onSelect={() => run(() => router.push(command.href))}
            >
              <command.icon />
              {command.label}
            </CommandItem>
          ))}
        </CommandGroup>
        <CommandSeparator />
        <CommandGroup heading="Account">
          <CommandItem
            onSelect={() =>
              run(() => {
                logout();
                router.push("/login");
              })
            }
          >
            <LogOut />
            Sign out
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}
