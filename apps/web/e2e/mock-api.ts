import type { Page } from "@playwright/test";

/**
 * Backend mocks. The app calls the API origin directly
 * (NEXT_PUBLIC_API_URL, default http://localhost:8000), so routes match
 * on the /api/v1 path across any host.
 */

export const USER = {
  id: "u-1",
  email: "test@nexus.ai",
  full_name: "Test Researcher",
  role: "researcher",
  is_active: true,
  created_at: "2026-01-01T00:00:00Z",
  last_login_at: null,
};

const TOKENS = {
  access_token: "e2e-access",
  refresh_token: "e2e-refresh",
  token_type: "bearer",
  expires_in: 3600,
  user: USER,
};

const MEMORIES = [
  {
    id: "m-1",
    owner_id: "u-1",
    memory_type: "fact",
    content: "The user is researching multi-agent memory systems.",
    memory_metadata: { importance: 0.9, tags: ["research"] },
    embedding_model: "text-embedding-3-small",
    embedding_dimension: 1536,
    last_accessed_at: null,
    created_at: "2026-07-01T10:00:00Z",
    updated_at: "2026-07-01T10:00:00Z",
  },
  {
    id: "m-2",
    owner_id: "u-1",
    memory_type: "preference",
    content: "Prefers concise answers with citations.",
    memory_metadata: { importance: 0.7 },
    embedding_model: "text-embedding-3-small",
    embedding_dimension: 1536,
    last_accessed_at: null,
    created_at: "2026-07-02T10:00:00Z",
    updated_at: "2026-07-02T10:00:00Z",
  },
];

const DOCUMENT = {
  id: "d-1",
  filename: "memory-survey.pdf",
  content_type: "application/pdf",
  checksum: "abc",
  doc_metadata: {},
  text_preview: "A survey of memory architectures…",
  created_at: "2026-07-05T10:00:00Z",
  updated_at: "2026-07-05T10:00:00Z",
  chunks: [
    {
      id: "c-1",
      chunk_index: 0,
      text: "Agents share one memory substrate, so context compounds.",
      token_count: 12,
      start_char: 0,
      end_char: 60,
      chunk_metadata: {},
    },
  ],
};

/** Server turn id — addresses the attribution measured for this answer. */
const MESSAGE_ID = "11111111-1111-4111-8111-111111111111";

/**
 * SSE body exercising the full v2 event protocol. Every frame carries
 * `message_id` at the envelope's top level, as the real protocol does — the
 * client reads it from there, not from the payload.
 */
const STREAM_BODY = [
  'event: meta\ndata: {"agent_name":"ResearchAgent","model_used":"gpt-4o"}',
  'event: thinking\ndata: {"text":"Comparing retrieval strategies."}',
  'event: tool_call\ndata: {"id":"t1","tool":"vector_search","input":{"query":"memory systems"}}',
  'event: tool_result\ndata: {"id":"t1","output":{"hits":3},"duration_ms":420}',
  'event: source\ndata: {"source":{"index":1,"kind":"document","document_id":"d-1","chunk_id":"c-1","filename":"memory-survey.pdf","text":"Agents share one memory substrate.","score":0.87}}',
  'event: delta\ndata: {"text":"Multi-agent memory works best "}',
  'event: delta\ndata: {"text":"with a shared substrate [1]."}',
  'event: done\ndata: {"usage":{"total_tokens":128}}',
  "",
]
  .map((frame) =>
    frame.startsWith("event:")
      ? frame.replace(/^data: \{/m, `data: {"message_id":"${MESSAGE_ID}",`)
      : frame,
  )
  .join("\n\n");

/**
 * Attribution for the streamed answer. The two claims are deliberately split:
 * one well-grounded, one that nothing retrieved supports — that pairing is
 * what the grounding view exists to show.
 */
const ANSWER_TEXT = "Multi-agent memory works best with a shared substrate [1].";
const ATTRIBUTION = {
  run_id: "22222222-2222-4222-8222-222222222222",
  message_id: MESSAGE_ID,
  status: "complete",
  route: "documents",
  query: "How does multi-agent memory work?",
  answer: ANSWER_TEXT,
  created_at: "2026-07-05T10:00:00Z",
  completed_at: "2026-07-05T10:00:02Z",
  claims: [
    {
      claim_index: 0,
      text: "Multi-agent memory works best",
      char_start: 0,
      char_end: 29,
      support_score: 0.82,
      supported: true,
      sources: [
        {
          retrieval_id: "33333333-3333-4333-8333-333333333333",
          chunk_id: "c-1",
          document_id: "d-1",
          filename: "memory-survey.pdf",
          excerpt: "Agents share one memory substrate, so context compounds.",
          rank: 0,
          causal_score: 0.74,
          necessity: 0.61,
          sufficiency: 0.55,
        },
      ],
    },
    {
      claim_index: 1,
      text: " with a shared substrate [1].",
      char_start: 29,
      char_end: 58,
      support_score: 0.12,
      supported: false,
      sources: [],
    },
  ],
  unsupported_claim_count: 1,
};

interface MockWorkspace {
  id: string;
  name: string;
  description: string | null;
  owner_id: string;
  created_at: string;
  updated_at: string;
  my_role: "owner" | "admin" | "member" | "viewer";
  member_count: number;
}

interface MockMember {
  user_id: string;
  email: string;
  full_name: string | null;
  role: "owner" | "admin" | "member" | "viewer";
  joined_at: string;
}

/** Per-test in-memory workspace state so collaboration flows are stateful. */
function createWorkspaceState() {
  const workspaces: MockWorkspace[] = [];
  const members: Record<string, MockMember[]> = {};
  const sharedSessions: Record<
    string,
    { id: string; title: string; workspace_id: string; pinned: boolean; created_at: string; updated_at: string }[]
  > = {};
  const sharedMemories: Record<string, unknown[]> = {};
  let seq = 0;
  return { workspaces, members, sharedSessions, sharedMemories, nextId: () => `ws-${++seq}` };
}

interface MockSession {
  id: string;
  title: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  messages: unknown[];
}

export async function mockApi(page: Page, opts: { asAdmin?: boolean } = {}) {
  const state = createWorkspaceState();
  /** Server-side conversation store, per test run. */
  const sessions = new Map<string, MockSession>();
  // Admin section (Phase 9) only renders for an admin role — most tests run
  // as the default researcher and never see it.
  const currentUser = opts.asAdmin ? { ...USER, role: "admin" } : USER;
  const currentTokens = { ...TOKENS, user: currentUser };

  // Mock the collaboration WebSocket: on connect, deliver a presence_state
  // frame so the client shows "connected" without a real server.
  await page.routeWebSocket(/\/api\/v1\/ws\/workspaces\//, (ws) => {
    ws.onMessage(() => {
      /* ignore client typing frames */
    });
    ws.send(
      JSON.stringify({
        type: "presence_state",
        payload: {
          users: [{ id: USER.id, email: USER.email, name: USER.full_name, role: "owner" }],
        },
        user: null,
        timestamp: new Date().toISOString(),
      }),
    );
  });

  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const method = request.method();
    const json = (status: number, body: unknown) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    const now = new Date().toISOString();

    // ---- Workspaces (stateful) -------------------------------------------
    if (path === "/workspaces" && method === "POST") {
      const body = route.request().postDataJSON() as { name: string; description?: string };
      const ws: MockWorkspace = {
        id: state.nextId(),
        name: body.name,
        description: body.description ?? null,
        owner_id: USER.id,
        created_at: now,
        updated_at: now,
        my_role: "owner",
        member_count: 1,
      };
      state.workspaces.push(ws);
      state.members[ws.id] = [
        { user_id: USER.id, email: USER.email, full_name: USER.full_name, role: "owner", joined_at: now },
      ];
      state.sharedSessions[ws.id] = [];
      state.sharedMemories[ws.id] = [];
      return json(201, ws);
    }
    if (path === "/workspaces" && method === "GET") {
      return json(200, state.workspaces);
    }
    const wsIdMatch = path.match(/^\/workspaces\/([^/]+)$/);
    if (wsIdMatch && method === "PATCH") {
      const ws = state.workspaces.find((w) => w.id === wsIdMatch[1]);
      if (!ws) return json(404, { error: { code: "not_found", message: path } });
      const body = route.request().postDataJSON() as { name?: string };
      if (body.name) ws.name = body.name;
      return json(200, ws);
    }
    if (wsIdMatch && method === "DELETE") {
      const idx = state.workspaces.findIndex((w) => w.id === wsIdMatch[1]);
      if (idx >= 0) state.workspaces.splice(idx, 1);
      return json(200, { message: "Workspace deleted" });
    }
    const membersMatch = path.match(/^\/workspaces\/([^/]+)\/members$/);
    if (membersMatch && method === "GET") {
      return json(200, state.members[membersMatch[1]] ?? []);
    }
    if (membersMatch && method === "POST") {
      const body = route.request().postDataJSON() as { email: string; role: MockMember["role"] };
      const member: MockMember = {
        user_id: `member-${body.email}`,
        email: body.email,
        full_name: body.email.split("@")[0],
        role: body.role,
        joined_at: now,
      };
      state.members[membersMatch[1]].push(member);
      const ws = state.workspaces.find((w) => w.id === membersMatch[1]);
      if (ws) ws.member_count = state.members[membersMatch[1]].length;
      return json(201, member);
    }
    const memberMatch = path.match(/^\/workspaces\/([^/]+)\/members\/([^/]+)$/);
    if (memberMatch && method === "PATCH") {
      const body = route.request().postDataJSON() as { role: MockMember["role"] };
      const list = state.members[memberMatch[1]] ?? [];
      const m = list.find((x) => x.user_id === memberMatch[2]);
      if (m) m.role = body.role;
      return json(200, m ?? {});
    }
    if (memberMatch && method === "DELETE") {
      const list = state.members[memberMatch[1]] ?? [];
      const idx = list.findIndex((x) => x.user_id === memberMatch[2]);
      if (idx >= 0) list.splice(idx, 1);
      return json(200, { message: "Member removed" });
    }
    const wsSessionsMatch = path.match(/^\/workspaces\/([^/]+)\/sessions$/);
    if (wsSessionsMatch && method === "GET") {
      const items = state.sharedSessions[wsSessionsMatch[1]] ?? [];
      return json(200, { items, total: items.length, limit: 100, offset: 0 });
    }
    const wsMemoriesMatch = path.match(/^\/workspaces\/([^/]+)\/memories$/);
    if (wsMemoriesMatch && method === "GET") {
      const items = state.sharedMemories[wsMemoriesMatch[1]] ?? [];
      return json(200, { items, total: items.length, limit: 50, offset: 0 });
    }

    // Sharing a session into a workspace.
    const sessionShareMatch = path.match(/^\/sessions\/([^/]+)$/);
    if (sessionShareMatch && method === "PATCH") {
      const body = route.request().postDataJSON() as { workspace_id?: string | null };
      if (body.workspace_id) {
        state.sharedSessions[body.workspace_id]?.push({
          id: sessionShareMatch[1],
          title: "Shared conversation",
          workspace_id: body.workspace_id,
          pinned: false,
          created_at: now,
          updated_at: now,
        });
      }
      return json(200, {
        id: sessionShareMatch[1],
        title: "Shared conversation",
        pinned: false,
        workspace_id: body.workspace_id ?? null,
        created_at: now,
        updated_at: now,
      });
    }
    const sharedMemoryMatch = path.match(/^\/memories\/([^/]+)$/);
    if (sharedMemoryMatch && method === "PATCH") {
      const body = route.request().postDataJSON() as { workspace_id?: string | null };
      const mem = { ...MEMORIES[0], id: sharedMemoryMatch[1], workspace_id: body.workspace_id ?? null };
      if (body.workspace_id) state.sharedMemories[body.workspace_id]?.push(mem);
      return json(200, mem);
    }

    if (path === "/auth/login" && method === "POST") {
      const body = route.request().postDataJSON() as { password?: string };
      if (body?.password === "wrong-password") {
        return json(401, {
          error: { code: "invalid_credentials", message: "Invalid email or password" },
        });
      }
      return json(200, currentTokens);
    }
    if (path === "/auth/me") return json(200, currentUser);
    if (path === "/auth/refresh") return json(200, currentTokens);
    if (path === "/auth/logout") return json(200, { message: "ok" });

    // ---- Admin compliance (Phase 9) ---------------------------------------
    const adminExportMatch = path.match(/^\/admin\/users\/([^/]+)\/export$/);
    if (adminExportMatch && method === "GET") {
      const targetId = adminExportMatch[1];
      return json(200, {
        exported_at: now,
        user: {
          id: targetId,
          email: "target.user@example.com",
          full_name: "Target User",
          role: "researcher",
          is_active: true,
          created_at: now,
          last_login_at: null,
        },
        sessions: [
          {
            id: "s-export-1",
            title: "Exported chat",
            pinned: false,
            created_at: now,
            updated_at: now,
            messages: [
              {
                id: "m-export-1",
                role: "user",
                content: "Hello",
                agent_name: null,
                model_used: null,
                created_at: now,
              },
            ],
          },
        ],
        memories: [
          {
            id: "mem-export-1",
            memory_type: "fact",
            content: "User prefers dark mode.",
            memory_metadata: {},
            created_at: now,
          },
        ],
        documents: [],
      });
    }
    const adminDeleteMatch = path.match(/^\/admin\/users\/([^/]+)$/);
    if (adminDeleteMatch && method === "DELETE") {
      return json(200, {
        message: "User and associated data permanently deleted",
        deleted: {
          chat_messages: 3,
          chat_sessions: 1,
          memories: 2,
          documents: 1,
          document_chunks: 4,
          workspace_memberships: 0,
        },
      });
    }

    if (path === "/agents/query/stream") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: STREAM_BODY,
      });
    }

    if (path === "/memories" && method === "GET") {
      return json(200, { items: MEMORIES, total: MEMORIES.length, limit: 200, offset: 0 });
    }
    if (path === "/memories/search") {
      return json(200, {
        query: "x",
        results: [{ memory: MEMORIES[0], score: 0.91 }],
      });
    }
    if (path.startsWith("/memories/") && method === "DELETE") {
      return json(200, { message: "deleted" });
    }

    if (path === "/documents/upload") {
      return json(201, {
        document: DOCUMENT,
        chunk_count: 1,
        embedding_model: "text-embedding-3-small",
        embedding_dimension: 1536,
      });
    }
    if (path === `/documents/${DOCUMENT.id}` && method === "GET") {
      return json(200, DOCUMENT);
    }
    if (path.startsWith("/documents/") && method === "DELETE") {
      return json(200, { message: "deleted" });
    }
    if (path === "/documents/search") return json(200, { query: "", results: [] });

    // Sessions are server-owned: the app reads and writes them here rather
    // than mirroring an IndexedDB copy, so these have to behave like the
    // real endpoints. `sessions` persists across requests within one test.
    if (path === "/sessions" && method === "GET") {
      return json(200, { items: [...sessions.values()] });
    }
    if (path === "/sessions" && method === "POST") {
      const body = JSON.parse(request.postData() ?? "{}");
      sessions.set(body.id, {
        id: body.id,
        title: body.title ?? "New chat",
        pinned: body.pinned ?? false,
        created_at: now,
        updated_at: now,
        messages: [],
      });
      return json(201, sessions.get(body.id));
    }
    const sessionMatch = path.match(/^\/sessions\/([^/]+)$/);
    if (sessionMatch) {
      const existing = sessions.get(sessionMatch[1]);
      if (method === "GET") {
        return existing
          ? json(200, existing)
          : json(404, { error: { code: "not_found", message: path } });
      }
      if (method === "PATCH" && existing) {
        Object.assign(existing, JSON.parse(request.postData() ?? "{}"), {
          updated_at: new Date().toISOString(),
        });
        return json(200, existing);
      }
      if (method === "DELETE") {
        sessions.delete(sessionMatch[1]);
        return json(200, { message: "deleted" });
      }
    }
    const messagesMatch = path.match(/^\/sessions\/([^/]+)\/messages$/);
    if (messagesMatch && method === "POST") {
      const existing = sessions.get(messagesMatch[1]);
      if (existing) {
        existing.messages = JSON.parse(request.postData() ?? "{}").messages ?? [];
        existing.updated_at = new Date().toISOString();
      }
      return json(200, { message: "saved" });
    }

    if (path === "/documents" && method === "GET") {
      return json(200, { items: [DOCUMENT] });
    }

    if (path === `/attribution/${MESSAGE_ID}` && method === "GET") {
      return json(200, ATTRIBUTION);
    }

    if (path === "/health") return json(200, { message: "ok" });

    return json(404, { error: { code: "not_found", message: path } });
  });
}

export async function login(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(USER.email);
  await page.getByLabel("Password").fill("correct-horse");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL("**/chat");
}
