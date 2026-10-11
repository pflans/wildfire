import { useEffect, type ReactNode } from "react";
import { useLocation, useNavigate } from "react-router";
import { setUnauthorizedHandler } from "../api/client";
import { AuthContext, LOGIN_PATH, loginUrl } from "./context";

/** Sends the user to the login page, keeping where they were, when the API answers 401. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const location = useLocation();
  const here = location.pathname + location.search;

  useEffect(
    () =>
      setUnauthorizedHandler(() => {
        if (location.pathname !== LOGIN_PATH) navigate(loginUrl(here), { replace: true });
      }),
    [navigate, location.pathname, here],
  );

  return <AuthContext value={{ user: null }}>{children}</AuthContext>;
}
