"use client";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, refreshSession } from "./api";
import type { User } from "./types";

type State = { status: "loading" | "authed" | "anon"; user: User | null };
type Ctx = State & {
  login: (email: string, password: string, totp?: string) => Promise<void>;
  register: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  reloadUser: () => Promise<void>;
};

const AuthCtx = createContext<Ctx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "loading", user: null });

  // On first load, trade the HttpOnly refresh cookie for an access token.
  useEffect(() => {
    let alive = true;
    (async () => {
      const token = await refreshSession();
      if (!token) return alive && setState({ status: "anon", user: null });
      try {
        const user = await api.auth.me();
        if (alive) setState({ status: "authed", user });
      } catch {
        if (alive) setState({ status: "anon", user: null });
      }
    })();
    return () => { alive = false; };
  }, []);

  const reloadUser = useCallback(async () => {
    const user = await api.auth.me();
    setState({ status: "authed", user });
  }, []);

  const login = useCallback(async (email: string, password: string, totp?: string) => {
    await api.auth.login(email, password, totp);
    await reloadUser();
  }, [reloadUser]);

  const register = useCallback(async (email: string, password: string) => {
    await api.auth.register(email, password);
    await login(email, password);
  }, [login]);

  const logout = useCallback(async () => {
    await api.auth.logout().catch(() => {});
    setState({ status: "anon", user: null });
  }, []);

  const value = useMemo(() => ({ ...state, login, register, logout, reloadUser }),
    [state, login, register, logout, reloadUser]);
  return <AuthCtx.Provider value={value}>{children}</AuthCtx.Provider>;
}

export function useAuth(): Ctx {
  const c = useContext(AuthCtx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}
