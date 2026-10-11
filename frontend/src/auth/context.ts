import { createContext } from "react";
import type { Schemas } from "../api/client";

export type User = Schemas["User"];

export type AuthState = {
  /** The signed-in user, or null before GET /auth/me answers or when nobody is signed in. */
  user: User | null;
  /** Called by the login page once the API has accepted the credentials. */
  setUser: (user: User | null) => void;
};

export const AuthContext = createContext<AuthState>({ user: null, setUser: () => {} });

export const LOGIN_PATH = "/login";

export function loginUrl(next: string): string {
  return `${LOGIN_PATH}?${new URLSearchParams({ next })}`;
}

/** Only paths inside the app; "//host" and "/\host" would leave it. */
export function safeNext(next: string | null): string {
  return next && /^\/(?![/\\])/.test(next) ? next : "/reports";
}
