"use client";

import { useEffect } from "react";
import Link from "next/link";

import { NexusMark } from "@/components/brand/nexus-logo";
import { Button } from "@/components/ui/button";

export default function ErrorBoundary({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="bg-glow flex min-h-screen flex-col items-center justify-center gap-4 px-4 text-center">
      <NexusMark className="h-12 w-12 opacity-80" gradientId="nx-err" />
      <h1 className="font-display text-xl font-semibold tracking-tight">
        Something went wrong
      </h1>
      <p className="max-w-sm text-[13px] text-muted-foreground">
        An unexpected error interrupted this page. Your conversations and
        memories are safe.
      </p>
      {error.digest && (
        <p className="font-mono text-[11px] text-subtle">ref {error.digest}</p>
      )}
      <div className="mt-2 flex gap-2">
        <Button variant="gradient" size="sm" onClick={reset}>
          Try again
        </Button>
        <Button variant="outline" size="sm" asChild>
          <Link href="/chat">Back to chat</Link>
        </Button>
      </div>
    </main>
  );
}
