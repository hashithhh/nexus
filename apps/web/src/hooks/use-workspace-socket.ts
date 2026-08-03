"use client";

/**
 * Live workspace connection — Phase 5 collaboration client.
 *
 * Maintains one WebSocket to the active workspace room, with exponential
 * backoff reconnection (1s → 30s cap). Presence is kept in state; team
 * events invalidate the relevant queries and surface toasts so every
 * member sees membership/sharing changes without refreshing.
 */

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { qk } from "@/lib/query-keys";
import { workspaceSocketUrl } from "@/lib/workspaces-api";

export interface PresenceUser {
  id: string;
  email: string;
  name: string | null;
  role: string;
}

interface CollabEvent {
  type: string;
  payload: Record<string, unknown>;
  user: PresenceUser | null;
  timestamp: string;
}

const MAX_BACKOFF_MS = 30_000;

export function useWorkspaceSocket(workspaceId: string | null) {
  const [presence, setPresence] = useState<PresenceUser[]>([]);
  const [connected, setConnected] = useState(false);
  const queryClient = useQueryClient();
  const socketRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    if (!workspaceId) {
      setPresence([]);
      setConnected(false);
      return;
    }

    let disposed = false;
    let backoff = 1_000;
    let reconnectTimer: ReturnType<typeof setTimeout> | undefined;

    const connect = () => {
      if (disposed) return;
      const url = workspaceSocketUrl(workspaceId);
      if (!url) return;

      const socket = new WebSocket(url);
      socketRef.current = socket;

      socket.onopen = () => {
        backoff = 1_000;
        setConnected(true);
      };

      socket.onmessage = (raw) => {
        let event: CollabEvent;
        try {
          event = JSON.parse(raw.data as string) as CollabEvent;
        } catch {
          return;
        }
        const who = event.user?.name || event.user?.email || "A teammate";
        switch (event.type) {
          case "presence_state":
            setPresence((event.payload.users as PresenceUser[]) ?? []);
            break;
          case "presence_join":
            if (event.user) {
              const joined = event.user;
              setPresence((current) =>
                current.some((u) => u.id === joined.id)
                  ? current
                  : [...current, joined],
              );
            }
            break;
          case "presence_leave":
            if (event.user) {
              const left = event.user;
              setPresence((current) => current.filter((u) => u.id !== left.id));
            }
            break;
          case "session_shared":
            void queryClient.invalidateQueries({
              queryKey: qk.workspaceSessions(workspaceId),
            });
            toast.info(`${who} shared "${event.payload.title as string}"`);
            break;
          case "session_unshared":
            void queryClient.invalidateQueries({
              queryKey: qk.workspaceSessions(workspaceId),
            });
            break;
          case "memory_shared":
            void queryClient.invalidateQueries({
              queryKey: qk.workspaceMemories(workspaceId),
            });
            toast.info(`${who} shared a memory with the team`);
            break;
          case "member_added":
          case "member_removed":
          case "member_role_changed":
            void queryClient.invalidateQueries({
              queryKey: qk.workspaceMembers(workspaceId),
            });
            void queryClient.invalidateQueries({ queryKey: qk.workspaces });
            if (event.type === "member_added") {
              toast.info(`${event.payload.email as string} joined the workspace`);
            }
            break;
          default:
            break;
        }
      };

      socket.onclose = (closeEvent) => {
        setConnected(false);
        socketRef.current = null;
        // 4401 = auth rejection; reconnecting with the same token is futile.
        if (disposed || closeEvent.code === 4401) return;
        reconnectTimer = setTimeout(connect, backoff);
        backoff = Math.min(backoff * 2, MAX_BACKOFF_MS);
      };

      socket.onerror = () => {
        socket.close();
      };
    };

    connect();

    return () => {
      disposed = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      socketRef.current?.close(1000);
      socketRef.current = null;
      setPresence([]);
      setConnected(false);
    };
  }, [workspaceId, queryClient]);

  return { presence, connected };
}
