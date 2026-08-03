import Link from "next/link";

import { NexusMark } from "@/components/brand/nexus-logo";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="bg-glow flex min-h-screen flex-col items-center justify-center gap-4 px-4 text-center">
      <NexusMark className="h-12 w-12 opacity-80" gradientId="nx-404" />
      <p className="font-mono text-xs tracking-widest text-subtle">404</p>
      <h1 className="font-display text-xl font-semibold tracking-tight">
        This page doesn&apos;t exist
      </h1>
      <p className="max-w-sm text-[13px] text-muted-foreground">
        The page may have moved, or the link is wrong. Your work is safe.
      </p>
      <Button variant="gradient" size="sm" asChild className="mt-2">
        <Link href="/chat">Back to chat</Link>
      </Button>
    </main>
  );
}
