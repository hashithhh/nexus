"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Download,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Trash2,
  Users,
} from "lucide-react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { qk } from "@/lib/query-keys";
import { sessionRepo, type ChatSession } from "@/lib/sessions";
import { cn } from "@/lib/utils";
import { downloadSessionExport, workspacesApi } from "@/lib/workspaces-api";
import { useWorkspaceStore } from "@/store/workspace-store";

function SessionRow({
  session,
  active,
  onNavigate,
  onRename,
  onDelete,
}: {
  session: ChatSession;
  active: boolean;
  onNavigate?: () => void;
  onRename: (session: ChatSession) => void;
  onDelete: (session: ChatSession) => void;
}) {
  const queryClient = useQueryClient();
  const activeWorkspaceId = useWorkspaceStore((s) => s.activeWorkspaceId);
  const togglePin = useMutation({
    mutationFn: () => sessionRepo.togglePin(session.id, !session.pinned),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: qk.sessions }),
  });

  return (
    <div
      className={cn(
        "group relative flex h-8 items-center rounded-md transition-colors",
        active ? "bg-accent" : "hover:bg-accent/60",
      )}
    >
      <Link
        href={`/chat/${session.id}`}
        onClick={onNavigate}
        className={cn(
          "min-w-0 flex-1 truncate px-2.5 text-[12.5px] leading-8",
          active ? "text-foreground" : "text-muted-foreground",
        )}
      >
        {session.title}
      </Link>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-xs"
            aria-label={`Options for ${session.title}`}
            className="mr-1 opacity-0 focus-visible:opacity-100 group-hover:opacity-100 data-[state=open]:opacity-100"
          >
            <MoreHorizontal />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent side="right" align="start" className="w-44">
          <DropdownMenuItem onClick={() => togglePin.mutate()}>
            {session.pinned ? <PinOff /> : <Pin />}
            {session.pinned ? "Unpin" : "Pin"}
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => onRename(session)}>
            <Pencil />
            Rename
          </DropdownMenuItem>
          <DropdownMenuItem
            onClick={() => {
              if (!activeWorkspaceId) {
                toast.info("Select a workspace on the Team page first");
                return;
              }
              workspacesApi
                .shareSession(session.id, activeWorkspaceId)
                .then(() => toast.success(`Shared "${session.title}" with your team`))
                .catch((e: unknown) =>
                  toast.error(e instanceof Error ? e.message : "Share failed"),
                );
            }}
          >
            <Users />
            Share to team
          </DropdownMenuItem>
          <DropdownMenuItem
            onClick={() =>
              downloadSessionExport(session.id, "markdown", session.title).catch(
                (e: unknown) =>
                  toast.error(e instanceof Error ? e.message : "Export failed"),
              )
            }
          >
            <Download />
            Export .md
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            onClick={() => onDelete(session)}
            className="text-destructive focus:text-destructive [&_svg]:text-destructive"
          >
            <Trash2 />
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

export function SidebarSessions({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const router = useRouter();
  const queryClient = useQueryClient();

  const { data: sessions = [] } = useQuery({
    queryKey: qk.sessions,
    queryFn: () => sessionRepo.list(),
  });

  const [renaming, setRenaming] = useState<ChatSession | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [deleting, setDeleting] = useState<ChatSession | null>(null);

  const activeId = pathname.startsWith("/chat/")
    ? pathname.split("/")[2]
    : undefined;

  const pinned = sessions.filter((s) => s.pinned);
  const recent = sessions.filter((s) => !s.pinned).slice(0, 30);

  const renameMutation = useMutation({
    mutationFn: async () => {
      if (renaming) await sessionRepo.rename(renaming.id, renameValue);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: qk.sessions });
      if (renaming) {
        queryClient.invalidateQueries({ queryKey: qk.session(renaming.id) });
      }
      setRenaming(null);
    },
  });

  const deleteMutation = useMutation({
    mutationFn: async () => {
      if (deleting) await sessionRepo.remove(deleting.id);
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: qk.sessions });
      if (deleting && deleting.id === activeId) router.push("/chat");
      setDeleting(null);
    },
  });

  function openRename(session: ChatSession) {
    setRenameValue(session.title);
    setRenaming(session);
  }

  return (
    <div className="mt-4 flex min-h-0 flex-1 flex-col">
      <ScrollArea className="min-h-0 flex-1 px-3">
        {pinned.length > 0 && (
          <>
            <p className="px-2.5 pb-1 pt-2 text-[11px] font-medium uppercase tracking-wider text-subtle">
              Pinned
            </p>
            <div className="flex flex-col gap-0.5">
              {pinned.map((session) => (
                <SessionRow
                  key={session.id}
                  session={session}
                  active={session.id === activeId}
                  onNavigate={onNavigate}
                  onRename={openRename}
                  onDelete={setDeleting}
                />
              ))}
            </div>
          </>
        )}
        <p className="px-2.5 pb-1 pt-3 text-[11px] font-medium uppercase tracking-wider text-subtle">
          Recent
        </p>
        {recent.length === 0 && pinned.length === 0 ? (
          <p className="px-2.5 py-2 text-xs leading-relaxed text-subtle">
            No conversations yet. Start a new chat and it will appear here.
          </p>
        ) : (
          <div className="flex flex-col gap-0.5 pb-3">
            {recent.map((session) => (
              <SessionRow
                key={session.id}
                session={session}
                active={session.id === activeId}
                onNavigate={onNavigate}
                onRename={openRename}
                onDelete={setDeleting}
              />
            ))}
          </div>
        )}
      </ScrollArea>

      <Dialog
        open={!!renaming}
        onOpenChange={(open) => !open && setRenaming(null)}
      >
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>Rename conversation</DialogTitle>
          </DialogHeader>
          <Input
            value={renameValue}
            onChange={(e) => setRenameValue(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && renameMutation.mutate()}
            aria-label="Conversation name"
            autoFocus
          />
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setRenaming(null)}>
              Cancel
            </Button>
            <Button
              size="sm"
              onClick={() => renameMutation.mutate()}
              disabled={!renameValue.trim()}
            >
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete conversation</AlertDialogTitle>
            <AlertDialogDescription>
              “{deleting?.title}” will be permanently deleted from this
              device. This can&apos;t be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="destructive"
              onClick={() => deleteMutation.mutate()}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
