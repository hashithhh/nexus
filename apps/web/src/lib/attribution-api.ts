/**
 * Attribution API client. Types come from the generated API schema
 * (ADR-0007). Attribution is measured after the turn streams, off the request
 * path: poll `status` until it reports completed, then `get` the measurement.
 */

import { api, ApiClientError } from "@/lib/api-client";
import type { components } from "@/lib/api-schema.gen";

export type AttributionSource = components["schemas"]["AttributionSource"];
export type AttributionClaim = components["schemas"]["AttributionClaimOut"];
export type Attribution = components["schemas"]["AttributionResponse"];
type AttributionStatus = components["schemas"]["AttributionStatus"];

export const attributionApi = {
  status(messageId: string) {
    return api.get<AttributionStatus>(`/api/v1/attribution/${messageId}/status`);
  },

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
};

/** Claims the measurement layer could not ground in any retrieved chunk. */
export function unsupportedClaims(
  attribution: Attribution,
): AttributionClaim[] {
  return attribution.claims.filter((claim) => !claim.supported);
}
