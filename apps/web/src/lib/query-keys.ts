export const qk = {
  me: ["auth", "me"] as const,
  sessions: ["sessions"] as const,
  session: (id: string) => ["sessions", id] as const,
  documents: ["documents"] as const,
  document: (id: string) => ["documents", id] as const,
  health: ["health"] as const,
  attribution: (messageId: string) => ["attribution", messageId] as const,
};
