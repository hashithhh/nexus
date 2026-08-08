"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { Contrast, Monitor, Moon, ShieldAlert, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { toast } from "sonner";

import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import { useMounted } from "@/hooks/use-mounted";
import { api, ApiClientError } from "@/lib/api-client";
import type {
  AdminHardDeleteResult,
  AdminUserExport,
  MemoryListResponse,
} from "@/lib/api-types";
import { qk } from "@/lib/query-keys";
import { useAuthStore } from "@/store/auth-store";
import { useSettingsStore } from "@/store/settings-store";
import { cn } from "@/lib/utils";

const SECTIONS = [
  { id: "profile", label: "Profile" },
  { id: "appearance", label: "Appearance" },
  { id: "models", label: "Models" },
  { id: "memory", label: "Memory" },
  { id: "admin", label: "Admin" },
  { id: "about", label: "About" },
  { id: "danger", label: "Danger zone" },
] as const;

function Section({
  id,
  title,
  description,
  children,
}: {
  id: string;
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="scroll-mt-20">
      <h3 id={`${id}-title`} className="font-display text-[15px] font-semibold">
        {title}
      </h3>
      {description && (
        <p className="mt-0.5 text-[12.5px] text-muted-foreground">
          {description}
        </p>
      )}
      <div className="mt-3 rounded-lg border bg-surface p-4">{children}</div>
    </section>
  );
}

export default function SettingsPage() {
  const mounted = useMounted();
  const user = useAuthStore((s) => s.user);
  const { theme, setTheme } = useTheme();
  const queryClient = useQueryClient();
  const {
    model,
    temperature,
    maxTokens,
    setModel,
    setTemperature,
    setMaxTokens,
  } = useSettingsStore();

  const [forgetOpen, setForgetOpen] = useState(false);
  const [forgetText, setForgetText] = useState("");

  const isAdmin = user?.role === "admin";
  const visibleSections = isAdmin
    ? SECTIONS
    : SECTIONS.filter((section) => section.id !== "admin");

  const [adminUserId, setAdminUserId] = useState("");
  const [adminDeleteOpen, setAdminDeleteOpen] = useState(false);
  const [adminDeleteText, setAdminDeleteText] = useState("");

  const healthCheck = useMutation({
    mutationFn: async () => {
      const start = performance.now();
      await api.get("/health");
      return Math.round(performance.now() - start);
    },
    onSuccess: (latency) =>
      toast.success("API operational", { description: `${latency}ms round trip` }),
    onError: () => toast.error("API unreachable", {
      description: "Check that the backend is running.",
    }),
  });

  const forgetAll = useMutation({
    mutationFn: async () => {
      let deleted = 0;
      for (let i = 0; i < 10; i++) {
        const page = await api.get<MemoryListResponse>(
          "/api/v1/memories?limit=200",
        );
        if (page.items.length === 0) break;
        await Promise.all(
          page.items.map((m) => api.delete(`/api/v1/memories/${m.id}`)),
        );
        deleted += page.items.length;
        if (page.items.length >= page.total) break;
      }
      return deleted;
    },
    onSuccess: (deleted) => {
      queryClient.invalidateQueries({ queryKey: qk.memories });
      setForgetOpen(false);
      setForgetText("");
      toast.success(`Forgot ${deleted} memories`);
    },
    onError: () => toast.error("Couldn't clear memories. Try again."),
  });

  // Admin-only (Phase 9): data export / hard delete for a target user,
  // identified by id — this is a first cut with no user-search UI, so the
  // operator pastes the id directly. Both call the audit-logged admin
  // endpoints in app/api/routers/admin.py.
  const exportUserData = useMutation({
    mutationFn: async () => {
      const id = adminUserId.trim();
      if (!id) throw new Error("Enter a user id first");
      return api.get<AdminUserExport>(`/api/v1/admin/users/${id}/export`);
    },
    onSuccess: (data) => {
      const blob = new Blob([JSON.stringify(data, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `nexus-export-${data.user.id}.json`;
      link.click();
      URL.revokeObjectURL(url);
      toast.success("Export downloaded", {
        description: `${data.sessions.length} sessions · ${data.memories.length} memories · ${data.documents.length} documents`,
      });
    },
    onError: (err) =>
      toast.error("Export failed", {
        description:
          err instanceof ApiClientError
            ? err.message
            : "Check the user id and try again.",
      }),
  });

  const hardDeleteUser = useMutation({
    mutationFn: async () => {
      const id = adminUserId.trim();
      if (!id) throw new Error("Enter a user id first");
      return api.delete<AdminHardDeleteResult>(`/api/v1/admin/users/${id}`);
    },
    onSuccess: (data) => {
      setAdminDeleteOpen(false);
      setAdminDeleteText("");
      const counts = Object.entries(data.deleted)
        .filter(([, count]) => count > 0)
        .map(([key, count]) => `${count} ${key.replace(/_/g, " ")}`)
        .join(", ");
      toast.success("User permanently deleted", {
        description: counts || undefined,
      });
    },
    onError: (err) =>
      toast.error("Delete failed", {
        description:
          err instanceof ApiClientError
            ? err.message
            : "Check the user id and try again.",
      }),
  });

  const initials = (user?.full_name ?? user?.email ?? "?")
    .split(/[\s@]+/)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join("");

  const themeOptions = [
    { value: "dark", label: "Dark", icon: Moon },
    { value: "black", label: "Black", icon: Contrast },
    { value: "light", label: "Light", icon: Sun },
    { value: "system", label: "System", icon: Monitor },
  ] as const;

  return (
    <div className="mx-auto max-w-4xl px-4 py-6 sm:px-6">
      <header className="mb-6">
        <h2 className="font-display text-xl font-semibold tracking-tight">
          Settings
        </h2>
        <p className="mt-0.5 text-[13px] text-muted-foreground">
          Your profile, preferences, and controls.
        </p>
      </header>

      <div className="flex gap-8">
        <nav
          aria-label="Settings sections"
          className="sticky top-6 hidden h-fit w-40 shrink-0 md:block"
        >
          <ul className="space-y-0.5">
            {visibleSections.map((section) => (
              <li key={section.id}>
                <a
                  href={`#${section.id}`}
                  className={cn(
                    "block rounded-md px-2.5 py-1.5 text-[12.5px] text-muted-foreground transition-colors hover:bg-accent/60 hover:text-foreground",
                    section.id === "danger" && "text-destructive/80",
                  )}
                >
                  {section.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="min-w-0 flex-1 space-y-8">
          <Section
            id="profile"
            title="Profile"
            description="Account details from your Nexus identity."
          >
            <div className="flex items-center gap-4">
              <Avatar className="h-12 w-12">
                <AvatarFallback className="text-sm">{initials}</AvatarFallback>
              </Avatar>
              <div className="min-w-0 flex-1">
                <p className="truncate text-[14px] font-medium">
                  {user?.full_name ?? "—"}
                </p>
                <p className="truncate text-[12.5px] text-muted-foreground">
                  {user?.email ?? "—"}
                </p>
              </div>
              <div className="text-right">
                {user?.role && <Badge variant="primary">{user.role}</Badge>}
                {user?.created_at && (
                  <p className="mt-1 text-[11px] text-subtle">
                    Member since {format(new Date(user.created_at), "MMM yyyy")}
                  </p>
                )}
              </div>
            </div>
          </Section>

          <Section
            id="appearance"
            title="Appearance"
            description="Dark-first. Black is a neutral near-black variant; light is available."
          >
            <div className="flex gap-2">
              {themeOptions.map((option) => (
                <button
                  key={option.value}
                  onClick={() => setTheme(option.value)}
                  aria-pressed={mounted && theme === option.value}
                  className={cn(
                    "flex flex-1 flex-col items-center gap-1.5 rounded-lg border px-3 py-3 text-[12px] transition-colors",
                    mounted && theme === option.value
                      ? "border-primary/50 bg-primary/10 text-foreground"
                      : "border-border text-muted-foreground hover:text-foreground",
                  )}
                >
                  <option.icon className="h-4 w-4" />
                  {option.label}
                </button>
              ))}
            </div>
            <p className="mt-3 text-[11px] text-subtle">
              Motion follows your OS “reduce motion” preference automatically.
            </p>
          </Section>

          <Section
            id="models"
            title="Models"
            description="Applied to every agent query. Empty values use backend defaults."
          >
            <div className="space-y-5">
              <div className="space-y-2">
                <Label htmlFor="model">Model override</Label>
                <Input
                  id="model"
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  placeholder="Backend default"
                  className="font-mono text-xs"
                />
              </div>
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <Label>Temperature</Label>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                      {temperature !== null ? temperature.toFixed(2) : "default"}
                    </span>
                    {temperature !== null && (
                      <Button
                        variant="ghost"
                        size="xs"
                        onClick={() => setTemperature(null)}
                      >
                        Reset
                      </Button>
                    )}
                  </div>
                </div>
                <Slider
                  value={[temperature ?? 0.7]}
                  min={0}
                  max={2}
                  step={0.05}
                  onValueChange={([value]) => setTemperature(value)}
                  aria-label="Temperature"
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="max-tokens">Max tokens</Label>
                <Input
                  id="max-tokens"
                  type="number"
                  min={1}
                  value={maxTokens ?? ""}
                  onChange={(e) =>
                    setMaxTokens(
                      e.target.value ? Number(e.target.value) : null,
                    )
                  }
                  placeholder="Backend default"
                  className="w-40 font-mono text-xs"
                />
              </div>
            </div>
          </Section>

          <Section
            id="memory"
            title="Memory"
            description="Nexus extracts and recalls memories automatically during chats."
          >
            <div className="flex items-center justify-between gap-4">
              <p className="text-[12.5px] text-muted-foreground">
                Browse, search, and delete individual memories in the memory
                dashboard.
              </p>
              <Button variant="outline" size="sm" asChild>
                <Link href="/memory">Open memory</Link>
              </Button>
            </div>
          </Section>

          {isAdmin && (
            <Section
              id="admin"
              title="Admin"
              description="Data-subject export and hard-delete for any user (Phase 9 compliance layer). Audit-logged."
            >
              <div className="space-y-4">
                <div className="space-y-2">
                  <Label htmlFor="admin-user-id">Target user id</Label>
                  <Input
                    id="admin-user-id"
                    value={adminUserId}
                    onChange={(e) => setAdminUserId(e.target.value)}
                    placeholder="e.g. 3fa85f64-5717-4562-b3fc-2c963f66afa6"
                    className="font-mono text-xs"
                  />
                  <p className="text-[11px] text-subtle">
                    No user search yet — paste the user&apos;s id directly.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={!adminUserId.trim() || exportUserData.isPending}
                    onClick={() => exportUserData.mutate()}
                  >
                    {exportUserData.isPending ? "Exporting…" : "Export data"}
                  </Button>
                  <Button
                    variant="destructive"
                    size="sm"
                    disabled={!adminUserId.trim()}
                    onClick={() => setAdminDeleteOpen(true)}
                  >
                    Hard delete user
                  </Button>
                </div>
              </div>
            </Section>
          )}

          <Section
            id="about"
            title="About"
            description="Nexus — AI. Memory. Intelligence."
          >
            <dl className="space-y-2.5 text-[12.5px]">
              <div className="flex justify-between">
                <dt className="text-muted-foreground">Version</dt>
                <dd className="font-mono text-xs">0.1.0 · phase 4</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-muted-foreground">API endpoint</dt>
                <dd className="font-mono text-xs">
                  {process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000"}
                </dd>
              </div>
              <div className="flex items-center justify-between border-t pt-2.5">
                <dt className="text-muted-foreground">Connection</dt>
                <dd>
                  <Button
                    variant="outline"
                    size="xs"
                    onClick={() => healthCheck.mutate()}
                    disabled={healthCheck.isPending}
                  >
                    {healthCheck.isPending ? "Checking…" : "Test connection"}
                  </Button>
                </dd>
              </div>
            </dl>
          </Section>

          <Section
            id="danger"
            title="Danger zone"
            description="Irreversible actions. Proceed with care."
          >
            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="flex items-center gap-1.5 text-[13px] font-medium text-destructive">
                  <ShieldAlert className="h-4 w-4" />
                  Forget all memories
                </p>
                <p className="mt-0.5 text-[12px] text-muted-foreground">
                  Permanently deletes every stored memory from the backend.
                </p>
              </div>
              <Button
                variant="destructive"
                size="sm"
                onClick={() => setForgetOpen(true)}
              >
                Forget everything
              </Button>
            </div>
          </Section>
        </div>
      </div>

      <Dialog open={forgetOpen} onOpenChange={setForgetOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>Forget all memories</DialogTitle>
            <DialogDescription>
              Every memory Nexus has formed about you will be permanently
              deleted. Type <span className="font-mono text-destructive">FORGET</span>{" "}
              to confirm.
            </DialogDescription>
          </DialogHeader>
          <Input
            value={forgetText}
            onChange={(e) => setForgetText(e.target.value)}
            placeholder="FORGET"
            aria-label="Type FORGET to confirm"
            className="font-mono"
          />
          <DialogFooter>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setForgetOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              size="sm"
              disabled={forgetText !== "FORGET" || forgetAll.isPending}
              onClick={() => forgetAll.mutate()}
            >
              {forgetAll.isPending ? "Forgetting…" : "Forget all memories"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {isAdmin && (
        <Dialog open={adminDeleteOpen} onOpenChange={setAdminDeleteOpen}>
          <DialogContent className="max-w-md">
            <DialogHeader>
              <DialogTitle>Hard-delete user</DialogTitle>
              <DialogDescription>
                Permanently deletes user{" "}
                <span className="font-mono text-destructive">{adminUserId}</span>{" "}
                and everything they own — chat history, memories, documents,
                and workspace memberships. Cannot be undone. Type{" "}
                <span className="font-mono text-destructive">DELETE</span> to
                confirm.
              </DialogDescription>
            </DialogHeader>
            <Input
              value={adminDeleteText}
              onChange={(e) => setAdminDeleteText(e.target.value)}
              placeholder="DELETE"
              aria-label="Type DELETE to confirm"
              className="font-mono"
            />
            <DialogFooter>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setAdminDeleteOpen(false)}
              >
                Cancel
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={adminDeleteText !== "DELETE" || hardDeleteUser.isPending}
                onClick={() => hardDeleteUser.mutate()}
              >
                {hardDeleteUser.isPending ? "Deleting…" : "Hard delete user"}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
