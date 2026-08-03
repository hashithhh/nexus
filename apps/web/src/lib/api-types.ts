/**
 * TypeScript types matching the backend API contracts.
 * Single source of truth for frontend → API type safety.
 * These mirror @research/ts-types for standalone builds (e.g. Docker).
 */

export type UserRole = "admin" | "researcher" | "viewer";

export interface UserRead {
  id: string;
  email: string;
  full_name: string | null;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: UserRead;
}

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

export interface UserCreate {
  email: string;
  password: string;
  full_name?: string;
  role?: UserRole;
}

export interface UserLogin {
  email: string;
  password: string;
}

export interface ApiError {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

/* ----------------------------- Agents (Phase 4) --------------------------- */

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface AgentQueryRequest {
  query: string;
  model?: string;
  temperature?: number;
  max_tokens?: number;
  history?: ChatTurn[];
}

export interface AgentQueryResponse {
  agent_name: string;
  response: string;
  model_used: string;
}

/* ---------------------------- Memories (Phase 4) -------------------------- */

export interface MemoryRead {
  id: string;
  owner_id: string | null;
  memory_type: string;
  content: string;
  memory_metadata: Record<string, unknown>;
  embedding_model: string | null;
  embedding_dimension: number | null;
  last_accessed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MemoryListResponse {
  items: MemoryRead[];
  total: number;
  limit: number;
  offset: number;
}

export interface MemorySearchResult {
  memory: MemoryRead;
  score: number;
}

export interface MemorySearchResponse {
  query: string;
  results: MemorySearchResult[];
}

/* --------------------------- Documents (Phase 4) -------------------------- */

export interface ChunkRead {
  id: string;
  chunk_index: number;
  text: string;
  token_count: number;
  start_char: number;
  end_char: number;
  chunk_metadata: Record<string, unknown>;
}

export interface DocumentRead {
  id: string;
  filename: string;
  content_type: string;
  checksum: string;
  doc_metadata: Record<string, unknown>;
  text_preview: string | null;
  created_at: string;
  updated_at: string;
  chunks: ChunkRead[];
}

export interface DocumentUploadResponse {
  document: DocumentRead;
  chunk_count: number;
  embedding_model: string;
  embedding_dimension: number;
}

export interface DocumentSearchRequest {
  query: string;
  limit?: number;
  metadata_filter?: Record<string, unknown>;
}

export interface DocumentSearchResult {
  document_id: string;
  chunk_id: string;
  filename: string;
  text: string;
  score: number;
  metadata: Record<string, unknown>;
}

export interface DocumentSearchResponse {
  query: string;
  results: DocumentSearchResult[];
}
