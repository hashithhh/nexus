/**
 * Zustand auth store.
 *
 * Owns the current user, access/refresh tokens, and auth flow (login /
 * register / logout / refresh). All token mutations also sync to
 * localStorage so the session survives page reloads.
 */
import { create } from "zustand";
import { api, ApiClientError } from "@/lib/api-client";
import type { UserRead, TokenResponse, UserLogin, UserCreate } from "@/lib/api-types";

interface AuthState {
  user: UserRead | null;
  accessToken: string | null;
  refreshToken: string | null;
  isLoading: boolean;
  error: string | null;

  login: (payload: UserLogin) => Promise<void>;
  register: (payload: UserCreate) => Promise<void>;
  logout: () => void;
  refreshTokens: () => Promise<void>;
  fetchMe: () => Promise<void>;
  clearError: () => void;
}

function persistTokens(access: string, refresh: string) {
  try {
    localStorage.setItem("access_token", access);
    localStorage.setItem("refresh_token", refresh);
  } catch {
    /* storage unavailable */
  }
}

function clearTokens() {
  try {
    localStorage.removeItem("access_token");
    localStorage.removeItem("refresh_token");
  } catch {
    /* storage unavailable */
  }
}

function hydrateTokens(): { access: string | null; refresh: string | null } {
  try {
    return {
      access: localStorage.getItem("access_token"),
      refresh: localStorage.getItem("refresh_token"),
    };
  } catch {
    return { access: null, refresh: null };
  }
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  accessToken: hydrateTokens().access,
  refreshToken: hydrateTokens().refresh,
  isLoading: false,
  error: null,

  login: async (payload: UserLogin) => {
    set({ isLoading: true, error: null });
    try {
      const data = await api.post<TokenResponse>("/api/v1/auth/login", payload, {
        noAuth: true,
      });
      persistTokens(data.access_token, data.refresh_token);
      set({
        user: data.user,
        accessToken: data.access_token,
        refreshToken: data.refresh_token,
        isLoading: false,
      });
    } catch (err) {
      const message =
        err instanceof ApiClientError ? err.message : "Login failed";
      set({ error: message, isLoading: false });
      throw err;
    }
  },

  register: async (payload: UserCreate) => {
    set({ isLoading: true, error: null });
    try {
      const data = await api.post<TokenResponse>("/api/v1/auth/register", payload, {
        noAuth: true,
      });
      persistTokens(data.access_token, data.refresh_token);
      set({
        user: data.user,
        accessToken: data.access_token,
        refreshToken: data.refresh_token,
        isLoading: false,
      });
    } catch (err) {
      const message =
        err instanceof ApiClientError ? err.message : "Registration failed";
      set({ error: message, isLoading: false });
      throw err;
    }
  },

  logout: () => {
    const { refreshToken } = get();
    if (refreshToken) {
      // Best-effort: revoke the refresh token server-side (using the
      // still-valid access token, read from storage before it's cleared
      // below) so it cannot be replayed after this point. Never awaited or
      // allowed to throw — local logout happens unconditionally.
      api
        .post("/api/v1/auth/logout", { refresh_token: refreshToken })
        .catch(() => {
          /* revocation is best-effort; local logout already proceeds */
        });
    }
    clearTokens();
    set({ user: null, accessToken: null, refreshToken: null, error: null });
  },

  refreshTokens: async () => {
    const { refreshToken } = get();
    if (!refreshToken) return;
    try {
      const data = await api.post<TokenResponse>("/api/v1/auth/refresh", {
        refresh_token: refreshToken,
      }, { noAuth: true });
      persistTokens(data.access_token, data.refresh_token);
      set({
        accessToken: data.access_token,
        refreshToken: data.refresh_token,
      });
    } catch (err) {
      // Only an explicit rejection of the refresh token ends the session.
      // Network failures or server errors must not log the user out.
      if (
        err instanceof ApiClientError &&
        (err.status === 401 || err.status === 403)
      ) {
        get().logout();
      }
    }
  },

  fetchMe: async () => {
    const { accessToken } = get();
    if (!accessToken) return;
    try {
      const user = await api.get<UserRead>("/api/v1/auth/me");
      set({ user });
    } catch (err) {
      // Refresh only when the token is actually expired (401); transient
      // API downtime keeps the session intact.
      if (err instanceof ApiClientError && err.status === 401) {
        await get().refreshTokens();
      }
    }
  },

  clearError: () => set({ error: null }),
}));
