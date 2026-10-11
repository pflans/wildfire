import { Link, useSearchParams } from "react-router";

/** Placeholder until the backend has sign-in (#12). The API redirects here on 401. */
export function LoginPage() {
  const [params] = useSearchParams();
  const next = params.get("next");
  // Only paths inside the app; "//host" and "/\host" would leave it.
  const back = next && /^\/(?![/\\])/.test(next) ? next : "/reports";
  return (
    <main className="login">
      <section className="card">
        <div className="card-head">
          <h2>Sign in</h2>
        </div>
        <div className="card-body stack">
          <p>
            Your session has ended or you are not signed in. Sign-in is not available yet; it comes
            with authentication.
          </p>
          <p>
            <Link className="btn" to={back}>
              Back to the app
            </Link>
          </p>
        </div>
      </section>
    </main>
  );
}
