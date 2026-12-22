"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowDown } from "lucide-react";
import { Virtuoso, type VirtuosoHandle } from "react-virtuoso";

import { Button } from "@/components/ui/button";
import { Message } from "@/features/chat/components/message";
import { StreamingMessage } from "@/features/chat/components/streaming-message";
import type { SourceRef } from "@/lib/api-client";
import type { StoredMessage } from "@/lib/sessions";
import { useChatStore } from "@/store/chat-store";

const STREAM_SENTINEL = "__stream__" as const;
type Row = StoredMessage | typeof STREAM_SENTINEL;

interface MessageListProps {
  sessionId: string;
  messages: StoredMessage[];
  onRegenerate: () => void;
  onOpenSource?: (source: SourceRef) => void;
}

export function MessageList({
  sessionId,
  messages,
  onRegenerate,
  onOpenSource,
}: MessageListProps) {
  const virtuosoRef = useRef<VirtuosoHandle>(null);
  const atBottomRef = useRef(true);
  const [showJump, setShowJump] = useState(false);

  const isStreamingHere = useChatStore(
    (s) => s.isStreaming && s.sessionId === sessionId,
  );
  const streamText = useChatStore((s) => s.streamText);

  const rows: Row[] = isStreamingHere
    ? [...messages, STREAM_SENTINEL]
    : messages;

  // Someone who has just asked wants to see the answer, wherever they had
  // scrolled to. This runs before the effect below, which does the scrolling.
  useEffect(() => {
    if (isStreamingHere) atBottomRef.current = true;
  }, [isStreamingHere]);

  // Keep pinned to the bottom while tokens stream in.
  useEffect(() => {
    if (isStreamingHere && atBottomRef.current) {
      virtuosoRef.current?.scrollToIndex({
        index: rows.length - 1,
        align: "end",
        behavior: "auto",
      });
    }
  }, [streamText, isStreamingHere, rows.length]);

  return (
    <div className="absolute inset-0">
      <Virtuoso
        ref={virtuosoRef}
        className="h-full"
        data={rows}
        computeItemKey={(_, row) =>
          row === STREAM_SENTINEL ? STREAM_SENTINEL : row.id
        }
        initialTopMostItemIndex={Math.max(rows.length - 1, 0)}
        followOutput={(isAtBottom) => (isAtBottom ? "smooth" : false)}
        atBottomStateChange={(atBottom) => {
          atBottomRef.current = atBottom;
          setShowJump(!atBottom);
        }}
        increaseViewportBy={{ top: 400, bottom: 400 }}
        itemContent={(_, row) =>
          row === STREAM_SENTINEL ? (
            <StreamingMessage onOpenSource={onOpenSource} />
          ) : (
            <Message
              message={row}
              isLast={
                !isStreamingHere &&
                messages.length > 0 &&
                row.id === messages[messages.length - 1].id &&
                row.role === "assistant"
              }
              onRegenerate={onRegenerate}
              onOpenSource={onOpenSource}
            />
          )
        }
        components={{
          Header: () => <div className="h-4" />,
          Footer: () => <div className="h-6" />,
        }}
      />
      {showJump && (
        <div className="pointer-events-none absolute inset-x-0 bottom-3 flex justify-center">
          <Button
            variant="secondary"
            size="sm"
            className="pointer-events-auto gap-1.5 border shadow-elevated animate-fade-up"
            onClick={() =>
              virtuosoRef.current?.scrollToIndex({
                index: rows.length - 1,
                align: "end",
                behavior: "smooth",
              })
            }
          >
            <ArrowDown />
            Latest
          </Button>
        </div>
      )}
    </div>
  );
}
