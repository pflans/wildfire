import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { jsonResponse, renderApp } from "./test/render";

const healthy = {
  status: "ok",
  checks: { database: { status: "ok", schema_version: 3 } },
};

function mockFetch(response: () => Response | Promise<Response>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async () => response());
}

describe("app shell", () => {
  it("redirects / to the reports page", async () => {
    mockFetch(() => jsonResponse(healthy));
    const { router } = renderApp("/");
    expect(await screen.findByRole("heading", { level: 1, name: "Reports" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/reports");
  });

  it("highlights the nav item for the current route", async () => {
    mockFetch(() => jsonResponse(healthy));
    renderApp("/batches");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Batches" })).toHaveClass("active");
    expect(within(nav).getByRole("link", { name: "Reports" })).not.toHaveClass("active");
  });

  it("navigates with the rail", async () => {
    mockFetch(() => jsonResponse(healthy));
    renderApp("/reports");
    await userEvent.click(screen.getByRole("link", { name: "Jobs" }));
    expect(screen.getByRole("heading", { level: 1, name: "Jobs" })).toBeInTheDocument();
  });

  it("focuses search with / and searches reports", async () => {
    mockFetch(() => jsonResponse(healthy));
    const { router } = renderApp("/jobs");
    const user = userEvent.setup();
    await user.keyboard("/");
    const search = screen.getByRole("searchbox", { name: "Search reports" });
    expect(search).toHaveFocus();
    await user.type(search, "Lower Evergreen{Enter}");
    expect(router.state.location.pathname).toBe("/reports");
    expect(router.state.location.search).toBe("?q=Lower+Evergreen");
  });

  it("shows a not-found page for unknown routes", () => {
    renderApp("/nope");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });
});

describe("API status", () => {
  it("shows connected when the health check passes", async () => {
    const fetch = mockFetch(() => jsonResponse(healthy));
    renderApp("/reports");
    expect(await screen.findByText("API connected")).toBeInTheDocument();
    expect(screen.getByText(/database schema v3/)).toBeInTheDocument();
    const request = fetch.mock.calls[0]![0] as Request;
    expect(new URL(request.url).pathname).toBe("/api/v1/health");
    expect(request.credentials).toBe("same-origin");
  });

  it("shows the API error and retries", async () => {
    let calls = 0;
    mockFetch(() =>
      ++calls === 1
        ? jsonResponse({ error: { code: "internal_error", message: "Internal server error" } }, 500)
        : jsonResponse(healthy),
    );
    renderApp("/reports");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The API returned an error. Internal server error (HTTP 500).");
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("API connected")).toBeInTheDocument();
  });

  it("shows network failures", async () => {
    mockFetch(() => Promise.reject(new TypeError("Failed to fetch")));
    renderApp("/reports");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Cannot reach the API. Failed to fetch. Check that the Flask server is running.",
    );
  });
});

describe("auth", () => {
  it("sends the user to /login with the current path on a 401", async () => {
    mockFetch(() =>
      jsonResponse({ error: { code: "unauthorized", message: "Sign in required" } }, 401),
    );
    const { router } = renderApp("/reports?q=elm");
    await waitFor(() => expect(router.state.location.pathname).toBe("/login"));
    expect(router.state.location.search).toBe("?next=%2Freports%3Fq%3Delm");
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("signs in and goes to the next page", async () => {
    const fetch = mockFetch(() => jsonResponse({ id: 1, username: "alice", role: "editor" }));
    const { router } = renderApp(`/login?${new URLSearchParams({ next: "/batches" })}`);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "alice");
    await user.type(screen.getByLabelText("Password"), "a long password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(router.state.location.pathname).toBe("/batches"));
    const login = fetch.mock.calls
      .map(([request]) => request as Request)
      .find((request) => request.url.endsWith("/api/v1/auth/login"));
    expect(login?.method).toBe("POST");
    expect(await login?.clone().json()).toEqual({ username: "alice", password: "a long password" });
  });

  it("shows an error for bad credentials and stays on the page", async () => {
    mockFetch(() =>
      jsonResponse(
        { error: { code: "invalid_credentials", message: "Incorrect username or password." } },
        401,
      ),
    );
    const { router } = renderApp("/login");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "alice");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Incorrect username or password.");
    expect(router.state.location.pathname).toBe("/login");
  });

  it.each(["/", "/report.pdf", "/?ok=1"])(
    "loads server page %s with a full page load after sign-in",
    async (next) => {
      mockFetch(() => jsonResponse({ id: 1, username: "alice", role: "editor" }));
      const replace = vi.fn();
      vi.stubGlobal("location", { ...window.location, replace });
      try {
        const { router } = renderApp(`/login?${new URLSearchParams({ next })}`);
        const user = userEvent.setup();
        await user.type(screen.getByLabelText("Username"), "alice");
        await user.type(screen.getByLabelText("Password"), "a long password");
        await user.click(screen.getByRole("button", { name: "Sign in" }));
        await waitFor(() => expect(replace).toHaveBeenCalledWith(next));
        expect(router.state.location.pathname).toBe("/login");
      } finally {
        vi.unstubAllGlobals();
      }
    },
  );

  it.each(["//evil.example.com", "/\\evil.example.com", "https://evil.example.com"])(
    "falls back to /reports when next leaves the app: %s",
    async (next) => {
      mockFetch(() => jsonResponse({ id: 1, username: "alice", role: "editor" }));
      const { router } = renderApp(`/login?${new URLSearchParams({ next })}`);
      const user = userEvent.setup();
      await user.type(screen.getByLabelText("Username"), "alice");
      await user.type(screen.getByLabelText("Password"), "a long password");
      await user.click(screen.getByRole("button", { name: "Sign in" }));
      await waitFor(() => expect(router.state.location.pathname).toBe("/reports"));
    },
  );
});
