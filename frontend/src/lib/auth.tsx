import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api, setUnauthorizedHandler, tokenStore } from "./api";
import type { EntraConfig } from "./entra";
import type { Role, User } from "./types";

type AuthConfig = { mode: "dev" } | EntraConfig;

interface AuthState {
  user: User | null;
  loading: boolean;
  mode: AuthConfig["mode"] | null;
  /** dev: sign in as a synthetic persona. entra: redirect to Microsoft (staffId ignored). */
  login: (staffId?: string) => Promise<void>;
  logout: () => void;
  hasRole: (...roles: Role[]) => boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export const CONTROL_ROLES: Role[] = ["bed_manager", "ops_admin"];
const REFRESH_MS = 30 * 60 * 1000; // Entra access tokens live ~60-90 min

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [config, setConfig] = useState<AuthConfig | null>(null);
  const cfgRef = useRef<AuthConfig | null>(null);

  const loadMe = useCallback(async () => {
    try {
      setUser(await api<User>("/auth/me"));
    } catch {
      tokenStore.clear();
      setUser(null);
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    let timer: ReturnType<typeof setInterval> | undefined;
    (async () => {
      // An unreachable/unknown config endpoint means a local dev backend.
      const cfg = await api<AuthConfig>("/auth/config").catch((): AuthConfig => ({ mode: "dev" }));
      cfgRef.current = cfg;
      setConfig(cfg);
      if (cfg.mode === "entra") {
        const { entraToken } = await import("./entra");
        const t = await entraToken(cfg).catch(() => null);
        if (t) {
          tokenStore.set(t);
          await loadMe();
          timer = setInterval(async () => {
            const fresh = await entraToken(cfg).catch(() => null);
            if (fresh) tokenStore.set(fresh);
          }, REFRESH_MS);
        }
      } else if (tokenStore.get()) {
        await loadMe();
      }
      setLoading(false);
    })();
    return () => clearInterval(timer);
  }, [loadMe]);

  const login = useCallback(async (staffId?: string) => {
    const cfg = cfgRef.current;
    if (cfg?.mode === "entra") {
      const { entraLogin } = await import("./entra");
      await entraLogin(cfg);
      return;
    }
    const r = await api<{ access_token: string; user: User }>("/auth/dev-login", {
      method: "POST",
      json: { staff_id: staffId },
    });
    tokenStore.set(r.access_token);
    setUser(r.user);
  }, []);

  const logout = useCallback(() => {
    tokenStore.clear();
    setUser(null);
    const cfg = cfgRef.current;
    if (cfg?.mode === "entra") void import("./entra").then((m) => m.entraLogout(cfg));
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      user,
      loading,
      mode: config?.mode ?? null,
      login,
      logout,
      hasRole: (...roles) => !!user && user.roles.some((r) => roles.includes(r)),
    }),
    [user, loading, config, login, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
