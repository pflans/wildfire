import { createContext } from "react";

export type User = { name: string };

export type AuthState = {
  /** The signed-in user. Always null until the backend has sessions (#12). */
  user: User | null;
};

export const AuthContext = createContext<AuthState>({ user: null });

export const LOGIN_PATH = "/login";

export function loginUrl(next: string): string {
  return `${LOGIN_PATH}?${new URLSearchParams({ next })}`;
}
