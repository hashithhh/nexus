"use client";

import { memo, useState } from "react";
import { Check, Copy, RefreshCw } from "lucide-react";

import { NexusMark } from "@/components/brand/nexus-logo";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { AttributionPanel } from "@/features/chat/components/attribution-panel";
import { Markdown } from "@/features/chat/components/markdown";
import { ReasoningDisclosure } from "@/features/chat/components/reasoning";
import { SourceCards } from "@/features/chat/components/sources";
import { ToolCardList } from "@/features/chat/components/tool-card";
import type { SourceRef } from "@/lib/api-client";
import type { StoredMessage } from "@/lib/sessions";
import { cn } from "@/lib/utils";

function useCopy(text: string) {
  const [copied, setCopied] = useState(false);
  return {
    copied,
    copy: async () => {
      try {
        await navigator.clipboard.writeText(text);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      } catch {
        /* clipboard unavailable */
      }
    },
  };
}

interface MessageProps {
  message: StoredMessage;
  isLast: boolean;
  onRegenerate?: () => void;
  onOpenSource?: (source: SourceRef) => void;
}

function MessageImpl({
  message,
  isLast,
  onRegenerate,
  onOpenSource,
}: MessageProps) {
  const { copied, copy } = useCopy(message.content);

  if (message.role === "user") {
    return (
      <div className="mx-auto w-full max-w-3xl px-4 py-3">
        <div className="flex justify-end">
          <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-lg border border-border/70 bg-surface-elevated px-3.5 py-2.5 text-[13.5px] leading-relaxed sm:max-w-[75%]">
            {message.content}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="group mx-auto w-full max-w-3xl px-4 py-3">
      <div className="flex gap-3">
        <NexusMark className="mt-1 h-6 w-6" gradientId="nx-msg" />
        <div className="min-w-0 flex-1">
          {(message.agentName || message.modelUsed) && (
            <div className="mb-1.5 flex flex-wrap items-center gap-2">
              {message.agentName && (
                <Badge variant="primary">{message.agentName}</Badge>
              )}
              {message.modelUsed && (
                <span className="font-mono text-[11px] text-subtle">
                  {message.modelUsed}
                </span>
              )}
              {message.interrupted && <Badge variant="warning">Stopped</Badge>}
            </div>
          )}

          {message.reasoning && (
            <ReasoningDisclosure text={message.reasoning} />
          )}

          {message.toolCalls && message.toolCalls.length > 0 && (
            <ToolCardList
              calls={message.toolCalls.map((call) => ({
                ...call,
                status: call.isError ? ("error" as const) : ("done" as const),
              }))}
            />
          )}

          {message.error ? (
            <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3.5 py-2.5 text-[13px] text-destructive">
              {message.content}
            </div>
          ) : (
            <Markdown
              content={message.content}
              sources={message.sources}
              onOpenSource={onOpenSource}
            />
          )}

          {message.sources && message.sources.length > 0 && (
            <SourceCards sources={message.sources} onOpen={onOpenSource} />
          )}

          {/* Measured causation, not just what was retrieved. Renders itself
              away when the turn has no attribution. */}
          {message.serverMessageId && !message.error && (
            <AttributionPanel messageId={message.serverMessageId} />
          )}

          <div
            className={cn(
              "mt-2 flex items-center gap-1 opacity-0 transition-opacity duration-150",
              "group-hover:opacity-100 focus-within:opacity-100",
            )}
          >
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon-xs"
                  onClick={copy}
                  aria-label={copied ? "Copied" : "Copy message"}
                >
                  {copied ? <Check className="text-success" /> : <Copy />}
                </Button>
              </TooltipTrigger>
              <TooltipContent side="bottom">Copy</TooltipContent>
            </Tooltip>
            {isLast && onRegenerate && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant="ghost"
                    size="icon-xs"
                    onClick={onRegenerate}
                    aria-label="Regenerate response"
                  >
                    <RefreshCw />
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">Regenerate</TooltipContent>
              </Tooltip>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export const Message = memo(
  MessageImpl,
  (prev, next) =>
    prev.message.id === next.message.id &&
    prev.message.content === next.message.content &&
    // The server id arrives with the stream; without it here the attribution
    // panel would never mount on an already-rendered message.
    prev.message.serverMessageId === next.message.serverMessageId &&
    prev.isLast === next.isLast,
);
