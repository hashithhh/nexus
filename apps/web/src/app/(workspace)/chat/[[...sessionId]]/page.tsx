"use client";

import { useParams } from "next/navigation";

import { ChatView } from "@/features/chat/components/chat-view";

export default function ChatPage() {
  const params = useParams<{ sessionId?: string[] }>();
  const sessionId = params.sessionId?.[0];
  return <ChatView key={sessionId ?? "new"} sessionId={sessionId} />;
}
