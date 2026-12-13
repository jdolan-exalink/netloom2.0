import React, { createContext, useContext, useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { authApi } from "@/api/auth";
import type { Role, User } from "@/types/auth";
import { MFA_SETUP_EVENT, roleOf, setActiveOrg } from "@/lib/roles";

/** Only a superadmin may pick an organization: drop a stale choice for anyone else. */
function syncOrg(u: User) {
  if (u.is_superadmin !== true) setActiveOrg(null);
}

interface AuthContextValue {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  /** Dashboard role of the signed-in account (admin / operator / viewer). */
  role: Role;
  /** `otp`: the 6-digit code or a recovery code, when the account has MFA. */
  login: (username: string, password: string, authMethod?: string, otp?: string) => Promise<User>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const AUTH_METHOD_COOKIE = "netloom_auth_method";

function getAuthMethodFromCookie(): string {
  if (typeof document === "undefined") return "auto";
  const match = document.cookie.match(new RegExp("(^| )" + AUTH_METHOD_COOKIE + "=([^;]+)"));
  return match ? match[2] : "auto";
}

function setAuthMethodCookie(method: string) {
  if (typeof document === "undefined") return;
  const expires = new Date();
  expires.setFullYear(expires.getFullYear() + 1);
  document.cookie = `${AUTH_METHOD_COOKIE}=${method};expires=${expires.toUTCString()};path=/;SameSite=Lax`;
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient();
  const [user, setUser] = useState<User | null>(null);
  const [isLoading, setIsLoading] = useState(true);

  const refresh = async () => {
    try {
      const res = await authApi.me();
      syncOrg(res.data);
      setUser(res.data);
    } catch {
      setUser(null);
    }
  };

  useEffect(() => {
    refresh().finally(() => setIsLoading(false));
  }, []);

  // An API call answered "mfa_setup_required" (the requirement was turned on meanwhile):
  // reload the account so the app swaps to the setup screen.
  useEffect(() => {
    const onRequired = () => void refresh();
    window.addEventListener(MFA_SETUP_EVENT, onRequired);
    return () => window.removeEventListener(MFA_SETUP_EVENT, onRequired);
  }, []);

  const login = async (username: string, password: string, authMethod?: string, otp?: string): Promise<User> => {
    const method = authMethod || getAuthMethodFromCookie();
    await authApi.login(username, password, method, otp);
    setAuthMethodCookie(method);
    // The login answer is the token pair; the account (role, MFA state…) comes from /me.
    const me = await authApi.me();
    syncOrg(me.data);
    setUser(me.data);
    return me.data;
  };

  const logout = async () => {
    await authApi.logout();
    setActiveOrg(null);
    setUser(null);
    qc.clear();
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoading,
        isAuthenticated: user !== null,
        role: roleOf(user),
        login,
        logout,
        refresh,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
