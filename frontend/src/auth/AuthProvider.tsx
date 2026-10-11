import { useEffect, useState, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router";
import { api, setUnauthorizedHandler } from "../api/client";
import { AuthContext, LOGIN_PATH, loginUrl, type User } from "./context";

function isUser(value: unknown): value is User {
  return typeof (value as User | null)?.username === "string";
}

/**
 * Loads the signed-in user (GET /auth/me) and sends the user to the login page, keeping where
 * they were, when the API answers 401.
 */
export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const location = useLocation();
  const here = location.pathname + location.search;
  const [user, setUser] = useState<User | null>(null);

  useEffect(
    () =>
      setUnauthorizedHandler(() => {
        if (location.pathname !== LOGIN_PATH) navigate(loginUrl(here), { replace: true });
      }),
    [navigate, location.pathname, here],
  );

  useEffect(() => {
    let cancelled = false;
    api.GET("/api/v1/auth/me").then(
      ({ data }) => {
        if (!cancelled && isUser(data)) setUser(data);
      },
      () => {}, // Unreachable API: the pages that call it report that themselves.
    );
    return () => {
      cancelled = true;
    };
  }, []);

  return <AuthContext value={{ user, setUser }}>{children}</AuthContext>;
}
