import { useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ApiError, api, unwrap } from "../api/client";
import { isClientPath, safeNext } from "../auth/context";
import { useAuth } from "../auth/useAuth";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
    return error.status === 401 ? "Incorrect username or password." : error.message;
  }
  if (error instanceof ApiError) return `Sign-in failed: ${error.message}`;
  return "Cannot reach the server. Try again.";
}

/** Username and password form for POST /api/v1/auth/login. The API redirects here on 401. */
export function LoginPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { setUser } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const user = unwrap(await api.POST("/api/v1/auth/login", { body: { username, password } }));
      setUser(user);
      const next = safeNext(params.get("next"));
      // Legacy pages such as "/" are served by Flask, not the client router.
      if (isClientPath(next)) navigate(next, { replace: true });
      else window.location.replace(next);
    } catch (e) {
      setError(errorMessage(e));
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <section className="card">
        <div className="card-head">
          <h2>Sign in</h2>
        </div>
        <form className="card-body stack" onSubmit={submit}>
          {error && (
            <div className="banner bad" role="alert">
              <span className="i i-error" aria-hidden="true"></span>
              <div className="body">{error}</div>
            </div>
          )}
          <div>
            <label className="lbl" htmlFor="login-username">
              Username
            </label>
            <input
              id="login-username"
              className="input"
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              required
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div>
            <label className="lbl" htmlFor="login-password">
              Password
            </label>
            <input
              id="login-password"
              className="input"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button type="submit" className="btn primary" disabled={busy}>
            Sign in
          </button>
        </form>
      </section>
    </main>
  );
}
