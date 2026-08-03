"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Crown,
  Download,
  FileJson,
  Loader2,
  LogOut,
  Plus,
  Trash2,
  Users,
  Wifi,
  WifiOff,
} from "lucide-react";
import { toast } from "sonner";

import { EmptyState } from "@/components/shared/empty-state";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { useWorkspaceSocket } from "@/hooks/use-workspace-socket";
import { ApiClientError } from "@/lib/api-client";
import { qk } from "@/lib/query-keys";
import { cn } from "@/lib/utils";
import {
  canManage,
  canShare,
  downloadSessionExport,
  workspacesApi,
  type Workspace,
  type WorkspaceRole,
} from "@/lib/workspaces-api";
import { useAuthStore } from "@/store/auth-store";
import { useWorkspaceStore } from "@/store/workspace-store";

const ASSIGNABLE_ROLES: WorkspaceRole[] = ["admin", "member", "viewer"];

function errorMessage(error: unknown): string {
  if (error instanceof ApiClientError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong";
}

export default function TeamPage() {
  const queryClient = useQueryClient();
  const currentUser = useAuthStore((s) => s.user);
  const { activeWorkspaceId, setActiveWorkspace } = useWorkspaceStore();
  const [createOpen, setCreateOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<WorkspaceRole>("member");
  const [confirmDelete, setConfirmDelete] = useState<Workspace | null>(null);

  const workspacesQuery = useQuery({
    queryKey: qk.workspaces,
    queryFn: workspacesApi.list,
  });
  const workspaces = workspacesQuery.data ?? [];
  const active =
    workspaces.find((w) => w.id === activeWorkspaceId) ?? workspaces[0] ?? null;
  if (active && active.id !== activeWorkspaceId) {
    // Persisted id points at a workspace we no longer belong to.
    setActiveWorkspace(active.id);
  }

  const { presence, connected } = useWorkspaceSocket(active?.id ?? null);

  const membersQuery = useQuery({
    queryKey: qk.workspaceMembers(active?.id ?? "none"),
    queryFn: () => workspacesApi.members(active!.id),
    enabled: active != null,
  });
  const sessionsQuery = useQuery({
    queryKey: qk.workspaceSessions(active?.id ?? "none"),
    queryFn: () => workspacesApi.sharedSessions(active!.id),
    enabled: active != null,
  });
  const memoriesQuery = useQuery({
    queryKey: qk.workspaceMemories(active?.id ?? "none"),
    queryFn: () => workspacesApi.sharedMemories(active!.id),
    enabled: active != null,
  });

  const invalidateWorkspace = (id: string) => {
    void queryClient.invalidateQueries({ queryKey: qk.workspaces });
    void queryClient.invalidateQueries({ queryKey: qk.workspaceMembers(id) });
  };

  const createMutation = useMutation({
    mutationFn: () =>
      workspacesApi.create(newName.trim(), newDescription.trim() || undefined),
    onSuccess: (workspace) => {
      setCreateOpen(false);
      setNewName("");
      setNewDescription("");
      setActiveWorkspace(workspace.id);
      void queryClient.invalidateQueries({ queryKey: qk.workspaces });
      toast.success(`Workspace "${workspace.name}" created`);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  const inviteMutation = useMutation({
    mutationFn: () =>
      workspacesApi.invite(active!.id, inviteEmail.trim(), inviteRole),
    onSuccess: (member) => {
      setInviteEmail("");
      invalidateWorkspace(active!.id);
      toast.success(`${member.email} added as ${member.role}`);
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  const roleMutation = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: WorkspaceRole }) =>
      workspacesApi.setRole(active!.id, userId, role),
    onSuccess: () => invalidateWorkspace(active!.id),
    onError: (error) => toast.error(errorMessage(error)),
  });

  const removeMutation = useMutation({
    mutationFn: (userId: string) =>
      workspacesApi.removeMember(active!.id, userId),
    onSuccess: (_, userId) => {
      if (userId === currentUser?.id) {
        setActiveWorkspace(null);
        void queryClient.invalidateQueries({ queryKey: qk.workspaces });
        toast.success("You left the workspace");
      } else {
        invalidateWorkspace(active!.id);
        toast.success("Member removed");
      }
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => workspacesApi.remove(id),
    onSuccess: () => {
      setConfirmDelete(null);
      setActiveWorkspace(null);
      void queryClient.invalidateQueries({ queryKey: qk.workspaces });
      toast.success("Workspace deleted");
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  const unshareMutation = useMutation({
    mutationFn: (sessionId: string) =>
      workspacesApi.shareSession(sessionId, null),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: qk.workspaceSessions(active!.id),
      });
      toast.success("Session unshared");
    },
    onError: (error) => toast.error(errorMessage(error)),
  });

  if (workspacesQuery.isLoading) {
    return (
      <div className="mx-auto w-full max-w-5xl space-y-4 p-6">
        <Skeleton className="h-10 w-64" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (workspacesQuery.isError) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <EmptyState
          icon={Users}
          title="Couldn't load workspaces"
          description={errorMessage(workspacesQuery.error)}
          action={
            <Button onClick={() => workspacesQuery.refetch()}>Retry</Button>
          }
        />
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-5xl space-y-6 p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold">
            <Users className="size-6 text-primary" aria-hidden />
            Team
          </h1>
          <p className="text-sm text-muted-foreground">
            Shared workspaces, members, and live collaboration.
          </p>
        </div>
        <Button onClick={() => setCreateOpen(true)}>
          <Plus className="size-4" aria-hidden /> New workspace
        </Button>
      </header>

      {workspaces.length === 0 ? (
        <EmptyState
          icon={Users}
          title="No workspaces yet"
          description="Create a workspace to share conversations and memories with your team."
          action={
            <Button onClick={() => setCreateOpen(true)}>
              <Plus className="size-4" aria-hidden /> Create workspace
            </Button>
          }
        />
      ) : (
        <>
          <div
            className="flex flex-wrap gap-2"
            role="tablist"
            aria-label="Workspaces"
          >
            {workspaces.map((workspace) => (
              <button
                key={workspace.id}
                role="tab"
                aria-selected={workspace.id === active?.id}
                onClick={() => setActiveWorkspace(workspace.id)}
                className={cn(
                  "rounded-lg border px-3 py-1.5 text-sm transition-colors",
                  workspace.id === active?.id
                    ? "border-primary bg-primary/10 text-foreground"
                    : "border-border text-muted-foreground hover:bg-muted",
                )}
              >
                {workspace.name}
                <span className="ml-2 text-xs opacity-70">
                  {workspace.member_count}
                </span>
              </button>
            ))}
          </div>

          {active && (
            <div className="grid gap-6 lg:grid-cols-2">
              <Card>
                <CardHeader className="flex flex-row items-center justify-between space-y-0">
                  <CardTitle className="flex items-center gap-2 text-base">
                    Members
                    <Badge variant="outline" className="font-normal">
                      you are {active.my_role}
                    </Badge>
                  </CardTitle>
                  <span
                    className="flex items-center gap-1.5 text-xs text-muted-foreground"
                    title={connected ? "Live connection active" : "Reconnecting…"}
                  >
                    {connected ? (
                      <Wifi className="size-3.5 text-emerald-500" aria-hidden />
                    ) : (
                      <WifiOff className="size-3.5" aria-hidden />
                    )}
                    {presence.length} online
                  </span>
                </CardHeader>
                <CardContent className="space-y-3">
                  {canManage(active.my_role) && (
                    <form
                      className="flex gap-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (inviteEmail.trim()) inviteMutation.mutate();
                      }}
                    >
                      <Input
                        type="email"
                        placeholder="teammate@company.com"
                        value={inviteEmail}
                        onChange={(e) => setInviteEmail(e.target.value)}
                        aria-label="Invite by email"
                        className="flex-1"
                      />
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button variant="outline" className="w-24 capitalize">
                            {inviteRole}
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent>
                          {ASSIGNABLE_ROLES.map((role) => (
                            <DropdownMenuItem
                              key={role}
                              className="capitalize"
                              onSelect={() => setInviteRole(role)}
                            >
                              {role}
                            </DropdownMenuItem>
                          ))}
                        </DropdownMenuContent>
                      </DropdownMenu>
                      <Button type="submit" disabled={inviteMutation.isPending}>
                        {inviteMutation.isPending ? (
                          <Loader2 className="size-4 animate-spin" aria-hidden />
                        ) : (
                          "Invite"
                        )}
                      </Button>
                    </form>
                  )}

                  <ul className="divide-y divide-border">
                    {(membersQuery.data ?? []).map((member) => {
                      const online = presence.some(
                        (u) => u.id === member.user_id,
                      );
                      const isSelf = member.user_id === currentUser?.id;
                      return (
                        <li
                          key={member.user_id}
                          className="flex items-center justify-between gap-2 py-2"
                        >
                          <div className="min-w-0">
                            <p className="flex items-center gap-1.5 truncate text-sm">
                              <span
                                aria-label={online ? "online" : "offline"}
                                className={cn(
                                  "inline-block size-2 rounded-full",
                                  online
                                    ? "bg-emerald-500"
                                    : "bg-muted-foreground/30",
                                )}
                              />
                              {member.full_name || member.email}
                              {isSelf && (
                                <span className="text-xs text-muted-foreground">
                                  (you)
                                </span>
                              )}
                            </p>
                            <p className="truncate text-xs text-muted-foreground">
                              {member.email}
                            </p>
                          </div>
                          <div className="flex items-center gap-1.5">
                            {member.role === "owner" ? (
                              <Badge variant="primary" className="gap-1">
                                <Crown className="size-3" aria-hidden /> owner
                              </Badge>
                            ) : canManage(active.my_role) && !isSelf ? (
                              <DropdownMenu>
                                <DropdownMenuTrigger asChild>
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    className="h-7 capitalize"
                                  >
                                    {member.role}
                                  </Button>
                                </DropdownMenuTrigger>
                                <DropdownMenuContent>
                                  {ASSIGNABLE_ROLES.map((role) => (
                                    <DropdownMenuItem
                                      key={role}
                                      className="capitalize"
                                      onSelect={() =>
                                        roleMutation.mutate({
                                          userId: member.user_id,
                                          role,
                                        })
                                      }
                                    >
                                      {role}
                                    </DropdownMenuItem>
                                  ))}
                                </DropdownMenuContent>
                              </DropdownMenu>
                            ) : (
                              <Badge variant="outline" className="capitalize">
                                {member.role}
                              </Badge>
                            )}
                            {isSelf && member.role !== "owner" && (
                              <Button
                                variant="ghost"
                                size="icon"
                                className="size-7"
                                aria-label="Leave workspace"
                                onClick={() =>
                                  removeMutation.mutate(member.user_id)
                                }
                              >
                                <LogOut className="size-3.5" aria-hidden />
                              </Button>
                            )}
                            {!isSelf &&
                              member.role !== "owner" &&
                              canManage(active.my_role) && (
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  className="size-7 text-destructive"
                                  aria-label={`Remove ${member.email}`}
                                  onClick={() =>
                                    removeMutation.mutate(member.user_id)
                                  }
                                >
                                  <Trash2 className="size-3.5" aria-hidden />
                                </Button>
                              )}
                          </div>
                        </li>
                      );
                    })}
                  </ul>

                  {active.my_role === "owner" && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-destructive"
                      onClick={() => setConfirmDelete(active)}
                    >
                      <Trash2 className="size-3.5" aria-hidden /> Delete workspace
                    </Button>
                  )}
                </CardContent>
              </Card>

              <div className="space-y-6">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">
                      Shared conversations
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    {sessionsQuery.isError ? (
                      <p className="text-sm text-destructive">
                        Couldn&apos;t load shared conversations.{" "}
                        <button
                          className="underline"
                          onClick={() => sessionsQuery.refetch()}
                        >
                          Retry
                        </button>
                      </p>
                    ) : (sessionsQuery.data?.items ?? []).length === 0 ? (
                      <p className="text-sm text-muted-foreground">
                        Nothing shared yet. Use a conversation&apos;s menu to
                        share it with this workspace.
                      </p>
                    ) : (
                      <ul className="divide-y divide-border">
                        {sessionsQuery.data!.items.map((session) => (
                          <li
                            key={session.id}
                            className="flex items-center justify-between gap-2 py-2"
                          >
                            <span className="truncate text-sm">
                              {session.title}
                            </span>
                            <span className="flex shrink-0 items-center gap-1">
                              <Button
                                variant="ghost"
                                size="icon"
                                className="size-7"
                                aria-label={`Export ${session.title} as markdown`}
                                onClick={() =>
                                  downloadSessionExport(
                                    session.id,
                                    "markdown",
                                    session.title,
                                  ).catch((e) => toast.error(errorMessage(e)))
                                }
                              >
                                <Download className="size-3.5" aria-hidden />
                              </Button>
                              <Button
                                variant="ghost"
                                size="icon"
                                className="size-7"
                                aria-label={`Export ${session.title} as JSON`}
                                onClick={() =>
                                  downloadSessionExport(
                                    session.id,
                                    "json",
                                    session.title,
                                  ).catch((e) => toast.error(errorMessage(e)))
                                }
                              >
                                <FileJson className="size-3.5" aria-hidden />
                              </Button>
                              {canShare(active.my_role) && (
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 text-xs text-muted-foreground"
                                  onClick={() =>
                                    unshareMutation.mutate(session.id)
                                  }
                                >
                                  Unshare
                                </Button>
                              )}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">Team memory</CardTitle>
                  </CardHeader>
                  <CardContent>
                    {memoriesQuery.isError ? (
                      <p className="text-sm text-destructive">
                        Couldn&apos;t load team memory.{" "}
                        <button
                          className="underline"
                          onClick={() => memoriesQuery.refetch()}
                        >
                          Retry
                        </button>
                      </p>
                    ) : (memoriesQuery.data?.items ?? []).length === 0 ? (
                      <p className="text-sm text-muted-foreground">
                        No shared memories yet. Share one from the Memory page.
                      </p>
                    ) : (
                      <ul className="space-y-2">
                        {memoriesQuery.data!.items.slice(0, 8).map((memory) => (
                          <li
                            key={memory.id}
                            className="rounded-md border border-border p-2 text-sm"
                          >
                            <Badge
                              variant="outline"
                              className="mb-1 text-xs capitalize"
                            >
                              {memory.memory_type}
                            </Badge>
                            <p className="line-clamp-2">{memory.content}</p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </CardContent>
                </Card>
              </div>
            </div>
          )}
        </>
      )}

      <Dialog open={createOpen} onOpenChange={setCreateOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New workspace</DialogTitle>
            <DialogDescription>
              A shared space for your team&apos;s conversations and memories.
            </DialogDescription>
          </DialogHeader>
          <form
            className="space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              if (newName.trim()) createMutation.mutate();
            }}
          >
            <div className="space-y-2">
              <Label htmlFor="workspace-name">Name</Label>
              <Input
                id="workspace-name"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="Research Team"
                autoFocus
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="workspace-description">
                Description (optional)
              </Label>
              <Input
                id="workspace-description"
                value={newDescription}
                onChange={(e) => setNewDescription(e.target.value)}
                placeholder="What is this workspace for?"
              />
            </div>
            <DialogFooter>
              <Button
                type="submit"
                disabled={!newName.trim() || createMutation.isPending}
              >
                {createMutation.isPending ? (
                  <Loader2 className="size-4 animate-spin" aria-hidden />
                ) : (
                  "Create"
                )}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={confirmDelete != null}
        onOpenChange={(open) => !open && setConfirmDelete(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete “{confirmDelete?.name}”?</AlertDialogTitle>
            <AlertDialogDescription>
              Members lose access and shared content reverts to private. This
              cannot be undone from the app.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={() =>
                confirmDelete && deleteMutation.mutate(confirmDelete.id)
              }
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
