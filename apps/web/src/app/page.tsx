"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

import { NexusLoader } from "@/components/brand/nexus-logo-animated";
import { useAuthStore } from "@/store/auth-store";

export default function HomePage() {
  const router = useRouter();
  const accessToken = useAuthStore((s) => s.accessToken);

  useEffect(() => {
    router.replace(accessToken ? "/chat" : "/login");
  }, [accessToken, router]);

  return (
    <main className="flex h-screen items-center justify-center bg-background">
      <NexusLoader gradientId="nx-home" />
    </main>
  );
}
