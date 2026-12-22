"use client";

import { memo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, Copy, RefreshCw, ShieldAlert, ShieldCheck } from "lucide-react";

import { NexusMark } from "@/components/brand/nexus-logo";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { AttributionPanel } from "@/features/chat/components/attribution-panel";
import { GroundedAnswer } from "@/features/chat/components/grounded-answer";
import { Markdown } from "@/features/chat/components/markdown";
import { attributionApi } from "@/lib/attribution-api";
import { qk } from "@/lib/query-keys";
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
  const [grounded, setGrounded] = useState(false);

  // Shares the attribution panel's cache entry — mounting this costs no
  // extra request, and the toggle only appears once a measurement exists.
  const { data: attribution } = useQuery({
    queryKey: qk.attribution(message.serverMessageId ?? ""),
    queryFn: () => attributionApi.get(message.serverMessageId!),
    enabled: false, // Only the panel fetches, after status reaches completed.
  });
  const claims = attribution?.claims ?? [];
  const flagged = attribution?.unsupported_claim_count ?? 0;
  const contradicted = attribution?.contradicted_claim_count ?? 0;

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
        <NexusMark className="mt-1 h-6 w-6" gradientId={`nx-msg-${message.id}`} />
        <div className="min-w-0 flex-1">
          {(message.agentName || message.modelUsed || message.flagged || message.interrupted) && (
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
              {message.flagged && (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Badge variant="warning" className="gap-1">
                      <ShieldAlert className="h-3 w-3" />
                      Flagged
                    </Badge>
                  </TooltipTrigger>
                  <TooltipContent side="bottom">
                    {message.flaggedCategories?.length
                      ? `Content-safety flag: ${message.flaggedCategories.join(", ")}`
                      : "Content-safety flag"}
                  </TooltipContent>
                </Tooltip>
              )}
            </div>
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
          ) : grounded && claims.length > 0 ? (
            <GroundedAnswer content={message.content} claims={claims} />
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
            <AttributionPanel key={message.serverMessageId} messageId={message.serverMessageId} />
          )}

          <div
            className={cn(
              "mt-2 flex items-center gap-1 transition-opacity duration-150",
              // The grounding toggle stays visible while it is on, and when
              // something is flagged — a hidden warning is not a warning.
              grounded || flagged > 0
                ? "opacity-100"
                : "sm:opacity-0 group-hover:opacity-100 focus-within:opacity-100",
            )}
          >
            {claims.length > 0 && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    variant={grounded ? "secondary" : "ghost"}
                    size="xs"
                    onClick={() => setGrounded((on) => !on)}
                    aria-pressed={grounded}
                    className={cn(
                      "gap-1.5",
                      flagged > 0 && !grounded && "text-warning",
                      contradicted > 0 && !grounded && "text-destructive",
                    )}
                  >
                    <ShieldCheck className="h-3.5 w-3.5" />
                    {contradicted > 0
                      ? `${contradicted} possible ${contradicted === 1 ? "conflict" : "conflicts"}`
                      : flagged > 0
                        ? `${flagged} not confirmed`
                        : "Checked"}
                  </Button>
                </TooltipTrigger>
                <TooltipContent side="bottom">
                  {grounded
                    ? "Back to formatted answer"
                    : "Show the verdict on each sentence"}
                </TooltipContent>
              </Tooltip>
            )}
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
    // panel and the grounding toggle would never mount on an already-rendered
    // message. (Attribution itself arrives via React Query, which re-renders
    // this component through the store rather than through props.)
    prev.message.serverMessageId === next.message.serverMessageId &&
    prev.isLast === next.isLast,
);
