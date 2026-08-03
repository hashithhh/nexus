/**
 * Attribution API client — Phase 6.
 *
 * Wire shapes mirror apps/api/app/schemas/attribution.py exactly (snake_case
 * kept). Attribution is measured *after* the turn streams, off the request
 * path, so a fetch immediately after an answer legitimately 404s until the
 * measurement lands — callers must treat "not yet" as a normal state rather
 * than an error.
 */

import { api, ApiClientError } from "@/lib/api-client";

/** A retrieved chunk measured to have caused a claim. */
export interface AttributionSource {
  retrieval_id: string;
  chunk_id: string | null;
  document_id: string | null;
  filename: string | null;
  excerpt: string;
  /** 0 = strongest cause for this claim. */
  rank: number;
  causal_score: number;
  /** Support lost when this chunk is removed (leave-one-out). */
  necessity: number;
  /** Support this chunk provides alone. */
  sufficiency: number;
}

export interface AttributionClaim {
  claim_index: number;
  text: string;
  char_start: number;
  char_end: number;
  support_score: number;
  /** False means no retrieved chunk backs this claim. */
  supported: boolean;
  sources: AttributionSource[];
}

export interface Attribution {
  run_id: string;
  message_id: string;
  status: string;
  route: string;
  query: string;
  answer: string;
  created_at: string;
  completed_at: string | null;
  claims: AttributionClaim[];
  unsupported_claim_count: number;
}

/** One chunk's position before and after re-ranking under learned weights. */
export interface ReplayEntry {
  retrieval_id: string;
  document_id: string | null;
  filename: string | null;
  excerpt: string;
  contributed: boolean;
  original_rank: number;
  replayed_rank: number;
  /** Positive means the chunk moved up. */
  rank_delta: number;
  original_score: number;
  replayed_score: number;
}

export interface Replay {
  message_id: string;
  run_id: string;
  weights_version: number | null;
  /** False when nothing has been trained — every delta is then zero. */
  applied: boolean;
  changed: boolean;
  top_k: number;
  entries: ReplayEntry[];
  contributors_total: number;
  contributors_in_top_k_before: number;
  contributors_in_top_k_after: number;
  /** Causal chunks gained in the top k; negative is a regression. */
  improvement: number;
}

export const attributionApi = {
  /**
   * Attribution for one turn, or null when it has not been measured (yet, or
   * at all — capture can be disabled, and a turn that retrieved nothing has
   * nothing to attribute).
   */
  async get(messageId: string): Promise<Attribution | null> {
    try {
      return await api.get<Attribution>(`/api/v1/attribution/${messageId}`);
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 404) return null;
      throw err;
    }
  },

  /**
   * Re-rank this turn's evidence under the weights learned since it ran.
   * Deterministic and server-side cheap — no retrieval, no model calls.
   */
  replay: (messageId: string, topK?: number) =>
    api.post<Replay>(
      `/api/v1/attribution/${messageId}/replay${topK ? `?top_k=${topK}` : ""}`,
    ),
};

/** Claims the measurement layer could not ground in any retrieved chunk. */
export function unsupportedClaims(attribution: Attribution): AttributionClaim[] {
  return attribution.claims.filter((claim) => !claim.supported);
}
