import React, { createContext, useContext, useState, useEffect, useCallback } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getCurrentUser, loginUser, registerUser, startGuestSession } from "../api/authApi";
import type { CurrentUser } from "../api/authApi";
import { AUTH_EXPIRED_EVENT, clearSearchState } from "../sessionStorageKeys";

interface AuthContextType {
  token: string | null;
  isAuthenticated: boolean;
  login: (email: string, pass: string) => Promise<void>;
  register: (email: string, pass: string) => Promise<void>;
  /** Signs in as a new demo guest (sample resume, 24 hours) */
  startDemo: () => Promise<void>;
  logout: () => void;
  /** Who is signed in; null until loaded */
  user: CurrentUser | null;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(localStorage.getItem("token"));
  const queryClient = useQueryClient();

  const isAuthenticated = !!token;

  useEffect(() => {
    if (token) {
      localStorage.setItem("token", token);
    } else {
      localStorage.removeItem("token");
    }
  }, [token]);

  const login = async (email: string, pass: string) => {
    const res = await loginUser(email, pass);
    setToken(res.access_token);
  };

  const register = async (email: string, pass: string) => {
    queryClient.clear(); // a guest creating an account: nothing of theirs carries over
    clearSearchState();
    const res = await registerUser(email, pass);
    setToken(res.access_token);
  };

  const startDemo = async () => {
    queryClient.clear();
    clearSearchState();
    const res = await startGuestSession();
    localStorage.setItem("token", res.access_token); // before the first request that needs it
    setToken(res.access_token);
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

  useEffect(() => {
    window.addEventListener(AUTH_EXPIRED_EVENT, logout);
    return () => window.removeEventListener(AUTH_EXPIRED_EVENT, logout);
  }, [logout]);

  return (
    <AuthContext.Provider
      value={{ token, isAuthenticated, login, register, startDemo, logout, user: isAuthenticated ? user ?? null : null }}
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
