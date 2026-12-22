/**
 * HTTP client for the backend API.
 *
 * Reads the API base URL from the environment (set in .env.local) and
 * attaches the JWT access token to every request when available.
 */
const API_BASE =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

interface RequestOptions {
  body?: unknown;
  headers?: Record<string, string>;
  /** Override the default auth header attachment. */
  noAuth?: boolean;
}

class ApiClientError extends Error {
  constructor(
    public status: number,
    public code: string,
    public details?: Record<string, unknown>,
    message?: string,
  ) {
    super(message ?? code);
    this.name = "ApiClientError";
  }
}

interface ApiErrorBody {
  code?: string;
  message?: string;
  errors?: unknown;
}

/**
 * Build a message worth showing the user out of an error body.
 *
 * A 422 arrives as `{code: "validation_error", message: "Request validation
 * failed", errors: [{loc, msg}, ...]}`. The top-level message names neither
 * the field nor the reason, so rendering it alone leaves the user guessing
 * which input to change — fold the per-field messages in instead.
 */
function errorMessage(error: ApiErrorBody, fallback: string): string {
  const entries = Array.isArray(error.errors) ? error.errors : [];
  const parts = entries.flatMap((entry) => {
    const { loc, msg } = (entry ?? {}) as { loc?: unknown; msg?: unknown };
    if (typeof msg !== "string" || msg === "") return [];
    // Pydantic prefixes messages raised by custom validators with "Value error, ".
    const detail = msg.replace(/^Value error,\s*/, "");
    const field = Array.isArray(loc)
      ? loc.filter((part) => part !== "body").join(".")
      : "";
    return [field ? `${field}: ${detail}` : detail];
  });

  return parts.length > 0 ? parts.join("; ") : (error.message ?? fallback);
}

async function request<T>(
  method: HttpMethod,
  path: string,
  opts: RequestOptions = {},
): Promise<T> {
  const { body, headers = {}, noAuth = false } = opts;

  const token = noAuth ? null : getTokenFromStorage();
  if (!noAuth) {
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }
  }

  if (!(body instanceof FormData)) headers["Content-Type"] = "application/json";

  let res = await fetch(`${API_BASE}${path}`, {
    method,
    headers,
    body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
  });

  // Access tokens are short-lived; on 401 refresh once and retry.
  if (res.status === 401 && !noAuth && path !== "/api/v1/auth/logout") {
    const fresh = await refreshAccessToken(token);
    if (fresh) {
      headers["Authorization"] = `Bearer ${fresh}`;
      res = await fetch(`${API_BASE}${path}`, {
        method,
        headers,
        body: body instanceof FormData ? body : body ? JSON.stringify(body) : undefined,
      });
    }
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: { code: "unknown", message: res.statusText } }));
    const error = err?.error ?? { code: "unknown", message: res.statusText };
    throw new ApiClientError(
      res.status,
      error.code,
      error,
      errorMessage(error, res.statusText),
    );
  }

  // 204 No Content
  if (res.status === 204) {
    return undefined as T;
  }

  return res.json() as Promise<T>;
}

/* -------------------------------------------------------------------------- */
/*  Helpers                                                                    */
/* -------------------------------------------------------------------------- */

function getTokenFromStorage(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return localStorage.getItem("access_token");
  } catch {
    return null;
  }
}

/**
 * Single-flight refresh: concurrent 401s share one refresh call. Returns the
 * new access token, or null when there is no usable refresh token (the
 * caller's original 401 then surfaces and the UI routes to login).
 */
let refreshInFlight: { token: string; result: Promise<string | null> } | undefined;
type TokenListener = (access: string | null, refresh: string | null) => void;
let onTokensChanged: TokenListener | undefined;

export function observeTokenRefresh(listener: TokenListener) {
  onTokensChanged = listener;
}

function refreshAccessToken(failedAccess = getTokenFromStorage()): Promise<string | null> {
  // A response from a previous session must never replay under another account.
  if (!failedAccess || failedAccess !== getTokenFromStorage()) return Promise.resolve(null);
  if (refreshInFlight?.token === failedAccess) return refreshInFlight.result;
  const result = doRefresh().finally(() => {
    if (refreshInFlight?.result === result) refreshInFlight = undefined;
  });
  refreshInFlight = { token: failedAccess, result };
  return result;
}

async function doRefresh(): Promise<string | null> {
  let refreshToken: string | null;
  try {
    refreshToken = localStorage.getItem("refresh_token");
  } catch {
    return null;
  }
  if (!refreshToken) {
    onTokensChanged?.(null, null);
    return null;
  }

  const res = await fetch(`${API_BASE}/api/v1/auth/refresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  }).catch(() => null);
  if (!res) return null;

  if (!res.ok) {
    // Only an explicit rejection invalidates the session; transient server
    // errors leave the tokens in place for the next attempt.
    if (res.status === 401 || res.status === 403) {
      try {
        if (localStorage.getItem("refresh_token") !== refreshToken) return null;
        localStorage.removeItem("access_token");
        localStorage.removeItem("refresh_token");
        onTokensChanged?.(null, null);
      } catch {
        /* storage unavailable */
      }
    }
    return null;
  }

  const data = (await res.json().catch(() => null)) as {
    access_token?: string;
    refresh_token?: string;
  } | null;
  if (!data?.access_token || !data?.refresh_token) return null;
  try {
    if (localStorage.getItem("refresh_token") !== refreshToken) return null;
    localStorage.setItem("access_token", data.access_token);
    localStorage.setItem("refresh_token", data.refresh_token);
    onTokensChanged?.(data.access_token, data.refresh_token);
  } catch {
    /* storage unavailable */
  }
  return data.access_token;
}

/* -------------------------------------------------------------------------- */
/*  Public API                                                                 */
/* -------------------------------------------------------------------------- */

export const api = {
  get: <T>(path: string, opts?: RequestOptions) => request<T>("GET", path, opts),
  post: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>("POST", path, { ...opts, body }),
  put: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>("PUT", path, { ...opts, body }),
  patch: <T>(path: string, body?: unknown, opts?: RequestOptions) =>
    request<T>("PATCH", path, { ...opts, body }),
  delete: <T>(path: string, opts?: RequestOptions) =>
    request<T>("DELETE", path, opts),
};

/* -------------------------------------------------------------------------- */
/*  Streaming (SSE over fetch)                                                 */
/* -------------------------------------------------------------------------- */

/** A retrieved reference attached to an answer. "memory" appears only in old sessions. */
export interface SourceRef {
  index?: number;
  kind?: "document" | "web" | "memory";
  document_id?: string;
  chunk_id?: string;
  filename?: string;
  title?: string;
  url?: string;
  text?: string;
  score?: number;
}

export interface TokenUsage {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
}

/**
 * Normalized agent stream events. The parser accepts both today's backend
 * protocol (meta / delta / error / done) and the structured v2 protocol
 * (message_delta, agent_start/update/finish, tool_call, tool_result,
 * thinking, citation, source) — older backends simply emit fewer kinds.
 */
export type AgentStreamEvent =
  | { type: "delta"; text: string }
  | { type: "agent_start"; agent_name: string; model_used?: string }
  | { type: "agent_update"; agent_name?: string; message?: string }
  | {
      type: "agent_finish";
      agent_name?: string;
      duration_ms?: number;
      token_count?: number;
    }
  | { type: "thinking"; text: string }
  | {
      type: "tool_call";
      id?: string;
      tool: string;
      agent_name?: string;
      input?: unknown;
    }
  | {
      type: "tool_result";
      id?: string;
      tool?: string;
      output?: unknown;
      is_error?: boolean;
      duration_ms?: number;
    }
  | { type: "source"; source: SourceRef }
  | {
      type: "moderation";
      action: "flagged" | "blocked";
      categories: string[];
    }
  | { type: "error"; message: string }
  | { type: "done"; usage?: TokenUsage };

/**
 * Envelope-level facts that belong to the turn rather than to one event.
 * `messageId` is the server's id for the assistant turn — the key the
 * attribution API is addressed by, so it must survive to the stored message.
 */
export interface StreamEventMeta {
  messageId?: string;
  sessionId?: string;
}

type RawEvent = Record<string, unknown>;

const text = (raw: RawEvent): string =>
  typeof raw.text === "string"
    ? raw.text
    : typeof raw.content === "string"
      ? raw.content
      : "";

/** Maps a wire event (name + JSON payload) to a normalized event, or null. */
function normalizeEvent(name: string, raw: RawEvent): AgentStreamEvent | null {
  switch (name) {
    case "delta":
    case "message_delta":
      return { type: "delta", text: text(raw) };
    case "meta":
    case "agent_start":
      return {
        type: "agent_start",
        agent_name: String(raw.agent_name ?? "Agent"),
        model_used:
          typeof raw.model_used === "string" ? raw.model_used : undefined,
      };
    case "agent_update":
    case "context_update":
      return {
        type: "agent_update",
        agent_name:
          typeof raw.agent_name === "string" ? raw.agent_name : undefined,
        message: typeof raw.message === "string" ? raw.message : text(raw),
      };
    case "agent_finish":
    case "telemetry":
      return {
        type: "agent_finish",
        agent_name:
          typeof raw.agent_name === "string" ? raw.agent_name : undefined,
        duration_ms:
          typeof raw.duration_ms === "number" ? raw.duration_ms : undefined,
        token_count:
          typeof raw.token_count === "number" ? raw.token_count : undefined,
      };
    case "thinking":
    case "reasoning":
      return { type: "thinking", text: text(raw) };
    case "tool_call":
      return {
        type: "tool_call",
        id: typeof raw.id === "string" ? raw.id : undefined,
        tool: String(raw.tool ?? raw.name ?? "tool"),
        agent_name:
          typeof raw.agent_name === "string" ? raw.agent_name : undefined,
        input: raw.input,
      };
    case "tool_result":
      return {
        type: "tool_result",
        id: typeof raw.id === "string" ? raw.id : undefined,
        tool: typeof raw.tool === "string" ? raw.tool : undefined,
        output: raw.output ?? raw.result,
        is_error: raw.is_error === true,
        duration_ms:
          typeof raw.duration_ms === "number" ? raw.duration_ms : undefined,
      };
    case "source":
    case "citation": {
      const source = (raw.source ?? raw) as SourceRef;
      return { type: "source", source };
    }
    case "moderation":
      return {
        type: "moderation",
        action: raw.action === "blocked" ? "blocked" : "flagged",
        categories: Array.isArray(raw.categories)
          ? raw.categories.filter((c): c is string => typeof c === "string")
          : [],
      };
    case "error":
      return {
        type: "error",
        message:
          typeof raw.message === "string" ? raw.message : "Stream error",
      };
    case "done":
      return {
        type: "done",
        usage: (raw.usage as TokenUsage | undefined) ?? undefined,
      };
    default:
      // Unknown event kind — ignore so future backends stay compatible.
      return null;
  }
}

/**
 * POST to an SSE endpoint and dispatch normalized events to `onEvent`.
 * Resolves when the stream closes.
 */
async function streamPost(
  path: string,
  body: unknown,
  onEvent: (event: AgentStreamEvent, meta: StreamEventMeta) => void,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getTokenFromStorage();
  if (token) headers["Authorization"] = `Bearer ${token}`;

  let res = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (res.status === 401) {
    const fresh = await refreshAccessToken(token);
    if (fresh) {
      headers["Authorization"] = `Bearer ${fresh}`;
      res = await fetch(`${API_BASE}${path}`, {
        method: "POST",
        headers,
        body: JSON.stringify(body),
        signal,
      });
    }
  }

  if (!res.ok || !res.body) {
    const err = await res
      .json()
      .catch(() => ({ error: { code: "unknown", message: res.statusText } }));
    const error = err?.error ?? { code: "unknown", message: res.statusText };
    throw new ApiClientError(
      res.status,
      error.code,
      error,
      errorMessage(error, res.statusText),
    );
  }

  let reader = res.body.getReader();
  let received = 0;
  let messageId = "";
  let resumed = false;
  async function recover() {
    if (resumed || !received || !messageId || signal?.aborted) return false;
    resumed = true;
    const replay = await fetch(
      `${API_BASE}${path}/${encodeURIComponent(messageId)}?after=${received}`,
      { headers, signal, cache: "no-store" },
    );
    if (!replay.ok || !replay.body) return false;
    reader = replay.body.getReader();
    return true;
  }
  const decoder = new TextDecoder();
  let buffer = "";

  for (;;) {
    const { done, value } = await reader.read().catch(() => ({
      done: true as const, value: undefined,
    }));
    if (done) {
      if (signal?.aborted) return;
      if (await recover()) {
        buffer = "";
        decoder.decode();
        continue;
      }
      throw new Error("The response ended early. Please try again.");
    }
    buffer += decoder.decode(value, { stream: true });

    // Normalize after appending so a split CRLF pair stays intact.
    buffer = buffer.replace(/\r\n/g, "\n");
    let boundary: number;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);

      let eventName = "message";
      let data = "";
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trimStart() + "\n";
      }
      if (!data) continue;

      let parsed: RawEvent;
      try {
        parsed = JSON.parse(data) as RawEvent;
      } catch {
        throw new Error("Invalid response from the agent. Please try again.");
      }
      if (parsed && typeof parsed === "object") {
        // SSE v2 wraps fields in a {type, timestamp, session_id,
        // message_id, payload} envelope; older backends send fields flat.
        const raw =
          parsed.payload &&
          typeof parsed.payload === "object" &&
          !Array.isArray(parsed.payload)
            ? (parsed.payload as RawEvent)
            : parsed;
        const event = normalizeEvent(eventName, raw);
        if (event) {
          if (event.type === "delta" && typeof parsed.message_id === "string") {
            messageId = parsed.message_id;
            received++;
          }
          onEvent(event, {
            messageId:
              typeof parsed.message_id === "string"
                ? parsed.message_id
                : undefined,
            sessionId:
              typeof parsed.session_id === "string"
                ? parsed.session_id
                : undefined,
          });
          if (event.type === "done" || event.type === "error") {
            await reader.cancel().catch(() => undefined);
            return;
          }
        }
      }
    }
  }
}

export { ApiClientError, getTokenFromStorage, refreshAccessToken, streamPost };
