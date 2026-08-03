"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { AppShell } from "@/components/layout/app-shell";
import { NexusLoader } from "@/components/brand/nexus-logo-animated";
import { useMounted } from "@/hooks/use-mounted";
import { useAuthStore } from "@/store/auth-store";

export default function WorkspaceLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const router = useRouter();
  const mounted = useMounted();
  const { accessToken, user, fetchMe } = useAuthStore();

  useEffect(() => {
    if (!mounted) return;
    if (!accessToken) {
      router.replace("/login");
      return;
    }
    if (!user) fetchMe();
  }, [mounted, accessToken, user, fetchMe, router]);

  if (!mounted || !accessToken) {
    return (
      <div className="flex h-screen items-center justify-center bg-background">
        <NexusLoader gradientId="nx-splash" />
      </div>
    );
  }

  return <AppShell>{children}</AppShell>;
}
