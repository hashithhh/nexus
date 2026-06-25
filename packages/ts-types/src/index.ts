/**
 * Shared TypeScript type definitions for the Research Platform.
 *
 * This package is the single source of truth for types that cross the
 * frontend-backend boundary. The frontend's `api-types.ts` is generated from
 * (or mirrors) the types defined here.
 */

// ---- Common ----------------------------------------------------------------

export interface Id {
  id: string;
}

export interface Timestamps {
  created_at: string;
  updated_at: string;
}

// ---- Auth ------------------------------------------------------------------

export type UserRole = "admin" | "researcher" | "viewer";

export interface UserRead extends Id, Timestamps {
  email: string;
  full_name: string | null;
  role: UserRole;
  is_active: boolean;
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

// ---- Pagination ------------------------------------------------------------

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// ---- Errors ----------------------------------------------------------------

export interface ApiError {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
}
