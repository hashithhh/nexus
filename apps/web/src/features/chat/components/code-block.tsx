"use client";

import { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";

import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/**
 * Shiki-highlighted code block. Highlighting is skipped while the parent
 * message is still streaming (plain <pre> instead) — re-tokenizing on
 * every delta would burn the main thread.
 */
export function CodeBlock({
  code,
  language,
  streaming = false,
}: {
  code: string;
  language: string;
  streaming?: boolean;
}) {
  const [html, setHtml] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (streaming) return;
    let alive = true;
    (async () => {
      try {
        const { codeToHtml } = await import("shiki");
        const out = await codeToHtml(code, {
          lang: language,
          theme: "one-dark-pro",
        });
        if (alive) setHtml(out);
      } catch {
        // Unknown language — keep the plain fallback.
        if (alive) setHtml(null);
      }
    })();
    return () => {
      alive = false;
    };
  }, [code, language, streaming]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard unavailable */
    }
  }

  return (
    <div className="group/code my-3 overflow-hidden rounded-lg border bg-[#101422]">
      <div className="flex h-9 items-center justify-between border-b bg-surface px-3">
        <span className="font-mono text-[11px] text-muted-foreground">
          {language || "text"}
        </span>
        <Button
          variant="ghost"
          size="icon-xs"
          onClick={copy}
          aria-label={copied ? "Copied" : "Copy code"}
        >
          {copied ? <Check className="text-success" /> : <Copy />}
        </Button>
      </div>
      {html ? (
        <div
          className={cn(
            "overflow-x-auto text-xs leading-relaxed",
            "[&_pre]:!bg-transparent [&_pre]:p-3.5 [&_code]:font-mono",
          )}
          dangerouslySetInnerHTML={{ __html: html }}
        />
      ) : (
        <pre className="overflow-x-auto p-3.5 text-xs leading-relaxed">
          <code className="font-mono text-foreground/90">{code}</code>
        </pre>
      )}
    </div>
  );
}
