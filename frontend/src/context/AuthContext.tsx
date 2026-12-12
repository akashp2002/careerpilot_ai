import React, { createContext, useContext, useState, useEffect, useCallback } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getCurrentUser, keepDemoAsAccount, loginUser, registerUser, startGuestSession } from "../api/authApi";
import type { CurrentUser } from "../api/authApi";
import { AUTH_EXPIRED_EVENT, DEMO_ENDED_KEY, clearSearchState } from "../sessionStorageKeys";

interface AuthContextType {
  token: string | null;
  isAuthenticated: boolean;
  /** Signed in as a demo guest; known from the token before the user has loaded */
  isGuest: boolean;
  login: (email: string, pass: string) => Promise<void>;
  register: (email: string, pass: string) => Promise<void>;
  /** Signs in as a new demo guest (sample resume, 24 hours) */
  startDemo: () => Promise<void>;
  /** A demo guest creating an account: the demo becomes it. Resolves to whether their own resume was kept. */
  keepDemo: (email: string, pass: string) => Promise<boolean>;
  logout: () => void;
  /** Who is signed in; null until loaded */
  user: CurrentUser | null;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

/** What a login token says about itself. Not verified (the API does that):
 * only read to tell a demo from an account, and whether it has run out. */
function tokenClaims(token: string | null): { guest?: boolean; exp?: number } | null {
  if (!token) return null;
  try {
    const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(part + "=".repeat((4 - (part.length % 4)) % 4)));
  } catch {
    return null;
  }
}

/** The saved login, unless it has run out. A demo that ran out is noted, so
 * the home page can say so instead of showing a sign-in form. */
function savedToken(): string | null {
  const token = localStorage.getItem("token");
  const claims = tokenClaims(token);
  if (token && claims?.exp && claims.exp * 1000 <= Date.now()) {
    if (claims.guest) sessionStorage.setItem(DEMO_ENDED_KEY, "1");
    localStorage.removeItem("token");
    return null;
  }
  return token;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(savedToken);
  const queryClient = useQueryClient();

  const isAuthenticated = !!token;

  useEffect(() => {
    if (token) {
      localStorage.setItem("token", token);
    } else {
      localStorage.removeItem("token");
    }
  }, [token]);

  // A new login replaces whatever was cached for the one before it (a demo
  // guest signing in or signing up must not see the demo's data)
  const signInWith = (next: string) => {
    queryClient.clear();
    localStorage.setItem("token", next); // before the first request that needs it
    setToken(next);
  };

  const login = async (email: string, pass: string) => {
    const res = await loginUser(email, pass);
    clearSearchState();
    signInWith(res.access_token);
  };

  const register = async (email: string, pass: string) => {
    const res = await registerUser(email, pass);
    clearSearchState();
    signInWith(res.access_token);
  };

  const startDemo = async () => {
    const res = await startGuestSession();
    clearSearchState();
    sessionStorage.removeItem(DEMO_ENDED_KEY);
    signInWith(res.access_token);
  };

  const keepDemo = async (email: string, pass: string) => {
    const res = await keepDemoAsAccount(email, pass);
    if (!res.kept_resume) clearSearchState(); // results for the sample resume aren't the account's
    signInWith(res.access_token);
    return res.kept_resume;
  };

  const { data: user } = useQuery({
    queryKey: ["currentUser", token],
    queryFn: getCurrentUser,
    enabled: isAuthenticated,
    staleTime: 30_000,
  });

  // Drop everything tied to the signed-in user: cached API data (e.g. the
  // profile) and this tab's search results.
  const logout = useCallback(() => {
    setToken(null);
    clearSearchState();
    queryClient.clear();
  }, [queryClient]);

  // The API turned the login away: for a demo, its 24 hours are up
  useEffect(() => {
    const expired = () => {
      if (tokenClaims(localStorage.getItem("token"))?.guest) sessionStorage.setItem(DEMO_ENDED_KEY, "1");
      logout();
    };
    window.addEventListener(AUTH_EXPIRED_EVENT, expired);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, expired);
  }, [logout]);

  const isGuest = isAuthenticated && (user ? user.is_guest : Boolean(tokenClaims(token)?.guest));

  return (
    <AuthContext.Provider
      value={{
        token,
        isAuthenticated,
        isGuest,
        login,
        register,
        startDemo,
        keepDemo,
        logout,
        user: isAuthenticated ? user ?? null : null,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}
