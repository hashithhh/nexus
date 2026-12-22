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
      chunk_metadata: { page_start: 3, page_end: 3 },
    },
  ],
};

/** Server turn id — addresses the attribution measured for this answer. */
const MESSAGE_ID = "11111111-1111-4111-8111-111111111111";

// Match agents.py's envelope, json.dumps separators and 48-character deltas.
function streamBody({ query, session_id, model }: {
  query: string;
  session_id?: string;
  model?: string;
}) {
  function frame(type: string, payload: object) {
    const body = JSON.stringify({
      type,
      timestamp: new Date().toISOString().replace("Z", "000+00:00"),
      session_id: session_id ?? null,
      message_id: MESSAGE_ID,
      payload,
    }, null, 1)
      .replace(/,\n */g, ", ")
      .replace(/\n */g, "")
      .replace(/[^\x20-\x7e]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
    return `event: ${type}\ndata: ${body}\n\n`;
  }

  const agent_name = "ResearchAgent";
  const retrieval = { id: "retrieval", tool: "hybrid_retrieval" };
  const token_count = 128;
  return [
    frame("agent_start", { agent_name, model_used: model ?? "gpt-4o" }),
    frame("tool_call", {
      ...retrieval, agent_name, input: { query: Array.from(query).slice(0, 200).join("") },
    }),
    frame("tool_result", { ...retrieval, duration_ms: 420, output: { chunks: 1 } }),
    frame("citation", {
      source: {
        index: 1, kind: "document", chunk_id: "c-1", document_id: "d-1",
        filename: "memory-survey.pdf", text: "Agents share one memory substrate.", score: 0.87,
        page_start: 3, page_end: 3,
      },
    }),
    frame("telemetry", { agent_name, duration_ms: 800, token_count }),
    frame("agent_finish", { agent_name, duration_ms: 1230, token_count }),
    ...ANSWER_TEXT.match(/.{1,48}/g)!.map((text) => frame("delta", { text })),
    frame("done", { usage: { total_tokens: token_count } }),
  ].join("");
}

/** The check of the streamed answer, with one claim for each verdict. */
const ANSWER_TEXT =
  "Agents share one memory with a shared substrate [1]. Each agent keeps a private copy. This was tested in ten labs.";
const EVIDENCE = {
  text: "Agents share one memory substrate, so context compounds.",
  retrieval_id: "33333333-3333-4333-8333-333333333333",
  chunk_id: "c-1",
  document_id: "d-1",
  filename: "memory-survey.pdf",
  page_start: 3,
  page_end: 3,
};
const ATTRIBUTION = {
  run_id: "22222222-2222-4222-8222-222222222222",
  message_id: MESSAGE_ID,
  status: "completed",
  route: "documents",
  query: "How does multi-agent memory work?",
  answer: ANSWER_TEXT,
  created_at: "2026-07-05T10:00:00Z",
  completed_at: "2026-07-05T10:00:02Z",
  claims: [
    {
      claim_index: 0,
      text: "Agents share one memory with a shared substrate [1].",
      char_start: 0,
      char_end: 52,
      support_score: 0.82,
      supported: true,
      verdict: "supported",
      checked_by: "entailment",
      confidence: 0.98,
      evidence: EVIDENCE,
      sources: [
        {
          retrieval_id: "33333333-3333-4333-8333-333333333333",
          chunk_id: "c-1",
          document_id: "d-1",
          filename: "memory-survey.pdf",
          page_start: 3,
          page_end: 3,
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
      text: "Each agent keeps a private copy.",
      char_start: 53,
      char_end: 85,
      support_score: 0.41,
      supported: false,
      verdict: "contradicted",
      checked_by: "entailment",
      confidence: 0.97,
      evidence: EVIDENCE,
      sources: [],
    },
    {
      claim_index: 2,
      text: "This was tested in ten labs.",
      char_start: 86,
      char_end: 114,
      support_score: 0.12,
      supported: false,
      verdict: "not_found",
      checked_by: "entailment",
      confidence: 0.9,
      evidence: null,
      sources: [],
    },
  ],
  unsupported_claim_count: 2,
  contradicted_claim_count: 1,
};

interface MockSession {
  id: string;
  title: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  messages: unknown[];
}

export async function mockApi(
  page: Page,
  opts: { asAdmin?: boolean; emptyLibrary?: boolean } = {},
) {
  let documents = opts.emptyLibrary ? [] : [DOCUMENT];
  /** Server-side conversation store, per test run. */
  const sessions = new Map<string, MockSession>();
  // Admin section (Phase 9) only renders for an admin role — most tests run
  // as the default researcher and never see it.
  const currentUser = opts.asAdmin ? { ...USER, role: "admin" } : USER;
  const currentTokens = { ...TOKENS, user: currentUser };

  const jobs = [
    {id:"j-1",kind:"ingest",state:"dead",attempts:4,created_at:new Date().toISOString()},
    {id:"j-2",kind:"attribution",state:"completed",attempts:1,created_at:new Date(Date.now()-300000).toISOString()},
    {id:"j-3",kind:"ingest",state:"completed",attempts:1,created_at:new Date(Date.now()-500000).toISOString()},
  ];
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api\/v1/, "");
    const method = request.method();
    const json = (status: number, body: unknown) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    const now = new Date().toISOString();

    if (path === "/agents/activity") return json(200, {
      turns:12, completed:11, failed:1, calls:16, tokens:6480,
      mean_ms:2350,
    });
    if (path.startsWith("/jobs/") && path.endsWith("/events")) {
      return json(200, { truncated:false, events:[
        {event:"claimed",attempt:1,state:"running",occurred_at:"2026-12-01T08:00:00Z",error_code:null},
        {event:"reclaimed",attempt:2,state:"running",occurred_at:"2026-12-01T08:00:05Z",error_code:null},
        {event:"dead",attempt:4,state:"dead",occurred_at:"2026-12-01T08:00:20Z",error_code:"TimeoutError"},
      ] });
    }
    if (path === "/jobs") return json(200, jobs);
    if (path === "/jobs/ingest" && method === "POST") {
      if (!request.headers()["idempotency-key"] || !request.headers()["content-type"].startsWith("multipart/form-data")) return json(422,{});
      jobs.unshift({id:"j-"+(jobs.length+1),kind:"ingest",state:"queued",attempts:0,created_at:now});
      return json(202,jobs[0]);
    }
    if (path.startsWith("/jobs/") && method==="GET") {
      // A worker takes the job on the first status check and finishes by the next.
      const job=jobs.find(j=>j.id===path.split("/")[2]);
      if (!job) return json(404,{});
      if (job.state==="running") { job.state="completed"; documents=[DOCUMENT]; }
      if (job.state==="queued") job.state="running";
      return json(200,{...job,document_id:job.state==="completed"?DOCUMENT.id:null});
    }
    if (path.startsWith("/jobs/") && method==="POST") {
      const job=jobs.find(j=>j.id===path.split("/")[2]);
      if (!job) return json(404,{});
      job.state=path.endsWith("/retry")?"queued":"cancelled";
      return json(200,job);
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
          documents: 1,
          document_chunks: 4,
        },
      });
    }

    if (path === "/agents/query/stream") {
      return route.fulfill({
        status: 200,
        contentType: "text/event-stream",
        body: streamBody(request.postDataJSON()),
      });
    }

    if (path === "/documents/upload") {
      documents = [DOCUMENT];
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
      return json(200, { items: documents });
    }

    if (method === "GET" && /^\/attribution\/[^/]+\/status$/.test(path)) {
      return json(200, {
        status: path === `/attribution/${MESSAGE_ID}/status` ? "completed" : "none",
      });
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
