import { useEffect, useRef, type FormEvent } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import { useAuth } from "../auth/useAuth";

const NAV = [
  { to: "/reports", label: "Reports", icon: "i-report" },
  { to: "/batches", label: "Batches", icon: "i-layers" },
  { to: "/jobs", label: "Jobs", icon: "i-list" },
];

function initials(name: string): string {
  return name
    .split(/\s+/)
    .map((part) => part[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
}

function isTyping(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
  );
}

/** Top bar, navigation rail, and the routed page (docs/ux/design-system.md, "App shell"). */
export function AppShell() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const searchRef = useRef<HTMLInputElement>(null);

  // `/` focuses search (design system, "Accessibility").
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "/" && !isTyping(event.target)) {
        event.preventDefault();
        searchRef.current?.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  function onSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const q = searchRef.current?.value.trim() ?? "";
    navigate(q ? `/reports?${new URLSearchParams({ q })}` : "/reports");
  }

  return (
    <>
      <header className="topbar">
        <div className="product">
          <span className="mark" aria-hidden="true">
            <span></span>
            <span></span>
            <span></span>
          </span>
          <span className="name">
            <b>Wildfire</b> Reports
          </span>
        </div>
        <div className="scope">
          <span className="k">Batch</span>
          <span className="v">All batches</span>
        </div>
        <form className="search" role="search" onSubmit={onSearch}>
          <span className="i i-search" aria-hidden="true"></span>
          <input
            ref={searchRef}
            type="search"
            name="q"
            aria-label="Search reports"
            placeholder="Search address, ParcelID or BuildingID"
          />
        </form>
        <a
          className="iconbtn"
          href="/api/v1/docs"
          target="_blank"
          rel="noreferrer"
          aria-label="API docs"
          title="API docs"
        >
          <span className="i i-help"></span>
        </a>
        {user && (
          <span className="avatar" title={user.username}>
            {initials(user.username)}
          </span>
        )}
      </header>
      <div className="shell">
        <nav className="rail" aria-label="Main">
          {NAV.map(({ to, label, icon }) => (
            <NavLink key={to} to={to}>
              <span className="pill">
                <span className={`i ${icon}`} aria-hidden="true"></span>
              </span>
              {label}
            </NavLink>
          ))}
        </nav>
        <main className="main">
          <div className="page">
            <Outlet />
          </div>
        </main>
      </div>
    </>
  );
}
