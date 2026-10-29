import { useEffect, useRef, useState, type FormEvent } from "react";
import { NavLink, Outlet, useLocation, useNavigate, useSearchParams } from "react-router";
import { api, unwrap } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { Menu } from "../pages/report/Menu";
import { ProjectPicker } from "./ProjectPicker";

const SEARCH_DEBOUNCE_MS = 300;

const NAV = [
  { to: "/reports", label: "Reports", icon: "i-report" },
  { to: "/projects", label: "Projects", icon: "i-layers" },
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

/** "Oct 16, 6:00 PM MDT" in Mountain time, where the team works; null when missing or unparseable. */
function formatDeployTime(value: unknown): string | null {
  if (typeof value !== "string" || !value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleString("en-US", {
    timeZone: "America/Denver",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
}

/** The help menu's commit label from /api/v1/info: the short commit and, when known, the deploy
 * time; "Commit: unknown" when unset or unreachable. */
function useCommitLabel(): string {
  const [label, setLabel] = useState("Commit: unknown");
  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/v1/info", { signal: controller.signal })
      .then(unwrap)
      .then(
        (info) => {
          if (typeof info?.commit !== "string" || !info.commit) return;
          const deployed = formatDeployTime(info.deployed_at);
          setLabel(`Commit: ${info.commit.slice(0, 7)}${deployed ? ` · ${deployed}` : ""}`);
        },
        () => undefined,
      );
    return () => controller.abort();
  }, []);
  return label;
}

/** Top bar, navigation rail, and the routed page (docs/ux/design-system.md, "App shell"). */
export function AppShell() {
  const { user } = useAuth();
  const commitLabel = useCommitLabel();
  const navigate = useNavigate();
  const searchRef = useRef<HTMLInputElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const onReports = pathname === "/reports";
  const urlQ = onReports ? (params.get("q") ?? "") : "";

  // The box follows `q` in the URL (back/forward, "Clear filters"), unless the user is mid-typing.
  useEffect(() => {
    const input = searchRef.current;
    if (input && timer.current == null && input.value.trim() !== urlQ) input.value = urlQ;
  }, [urlQ]);

  useEffect(
    () => () => {
      if (timer.current != null) clearTimeout(timer.current);
    },
    [],
  );

  /** Go to /reports with `q`, keeping the other list params when already there. */
  function searchTo(q: string, replace: boolean) {
    const next = new URLSearchParams(onReports ? params : undefined);
    if (q) next.set("q", q);
    else next.delete("q");
    next.delete("page");
    const search = next.toString();
    navigate(search ? `/reports?${search}` : "/reports", { replace });
  }

  function onType() {
    if (!onReports) return;
    if (timer.current != null) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      searchTo(searchRef.current?.value.trim() ?? "", true);
    }, SEARCH_DEBOUNCE_MS);
  }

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
    if (timer.current != null) clearTimeout(timer.current);
    timer.current = null;
    searchTo(searchRef.current?.value.trim() ?? "", false);
  }

  return (
    <>
      <header className="topbar">
        <div className="product">
          <img className="mark" src="/favicon.svg" alt="" />
          <span className="name">
            <b>Wildfire</b> Reports
          </span>
        </div>
        <ProjectPicker />
        <form className="search" role="search" onSubmit={onSearch}>
          <span className="i i-search" aria-hidden="true"></span>
          <input
            ref={searchRef}
            type="search"
            name="q"
            defaultValue={urlQ}
            onChange={onType}
            aria-label="Search reports"
            placeholder="Search address, ParcelID or BuildingID"
          />
        </form>
        <Menu
          label="Help"
          icon="i-help"
          iconOnly
          items={[
            { label: commitLabel, href: "/info", sameTab: true },
            { label: "API documentation", href: "/api/v1/docs", newTab: true },
          ]}
        />
        {user && (
          <span className="avatar" title={user.name}>
            {initials(user.name)}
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
