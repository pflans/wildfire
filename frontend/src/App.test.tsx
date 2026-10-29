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

  it.each([
    ["/batches", "/projects"],
    ["/batches/3", "/projects/3"],
  ])("redirects the old %s link to %s", async (from, to) => {
    mockFetch(() => jsonResponse({ error: { code: "not_found", message: "Not found." } }, 404));
    const { router } = renderApp(from);
    await waitFor(() => expect(router.state.location.pathname).toBe(to));
  });

  it("highlights the nav item for the current route", async () => {
    mockFetch(() => jsonResponse(healthy));
    renderApp("/projects");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Projects" })).toHaveClass("active");
    expect(within(nav).getByRole("link", { name: "Reports" })).not.toHaveClass("active");
  });

  it("navigates with the rail", async () => {
    mockFetch(() => jsonResponse(healthy));
    renderApp("/reports");
    await userEvent.click(screen.getByRole("link", { name: "Projects" }));
    expect(screen.getByRole("heading", { level: 1, name: "Projects" })).toBeInTheDocument();
  });

  it("has no Jobs page until it is built (#94)", () => {
    renderApp("/jobs");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Jobs" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });

  it("focuses search with / and searches reports", async () => {
    mockFetch(() => jsonResponse(healthy));
    const { router } = renderApp("/projects");
    const user = userEvent.setup();
    await user.keyboard("/");
    const search = screen.getByRole("searchbox", { name: "Search reports" });
    expect(search).toHaveFocus();
    await user.type(search, "Lower Evergreen{Enter}");
    expect(router.state.location.pathname).toBe("/reports");
    expect(router.state.location.search).toBe("?q=Lower+Evergreen");
  });

  it("opens the help menu with the deployed commit and API docs", async () => {
    mockFetch(async () =>
      jsonResponse({ commit: "0123456789abcdef", deployed_at: "2026-10-17T00:00:00Z" }),
    );
    renderApp("/projects");
    const user = userEvent.setup();
    const button = screen.getByRole("button", { name: "Help" });
    expect(button).toHaveAttribute("aria-expanded", "false");

    await user.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("menu", { name: "Help" });
    expect(
      await within(menu).findByRole("menuitem", { name: "Commit: 0123456 · Oct 16, 6:00 PM MDT" }),
    ).toHaveAttribute("href", "/info");
    const commit = within(menu).getByRole("menuitem", {
      name: "Commit: 0123456 · Oct 16, 6:00 PM MDT",
    });
    expect(commit).not.toHaveAttribute("target");
    expect(commit).not.toHaveAttribute("download");
    const docs = within(menu).getByRole("menuitem", { name: "API documentation" });
    expect(docs).toHaveAttribute("href", "/api/v1/docs");
    expect(docs).toHaveAttribute("target", "_blank");

    await user.click(button);
    expect(screen.queryByRole("menu", { name: "Help" })).not.toBeInTheDocument();
  });

  it("closes the help menu on Escape and on a click outside", async () => {
    mockFetch(() => jsonResponse(healthy));
    renderApp("/projects");
    const user = userEvent.setup();
    const button = screen.getByRole("button", { name: "Help" });

    await user.click(button);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu", { name: "Help" })).not.toBeInTheDocument();

    await user.click(button);
    await user.click(screen.getByRole("heading", { level: 1, name: "Projects" }));
    expect(screen.queryByRole("menu", { name: "Help" })).not.toBeInTheDocument();
    expect(button).toHaveAttribute("aria-expanded", "false");
  });

  it("shows an unknown commit when GIT_SHA is unset", async () => {
    mockFetch(() => jsonResponse({ commit: null, deployed_at: null }));
    renderApp("/projects");
    await userEvent.click(screen.getByRole("button", { name: "Help" }));
    expect(screen.getByRole("menuitem", { name: "Commit: unknown" })).toBeInTheDocument();
  });

  it("shows the commit without a time when DEPLOY_TIME is not a date", async () => {
    mockFetch(async () => jsonResponse({ commit: "0123456789abcdef", deployed_at: "unknown" }));
    renderApp("/projects");
    await userEvent.click(screen.getByRole("button", { name: "Help" }));
    expect(await screen.findByRole("menuitem", { name: "Commit: 0123456" })).toBeInTheDocument();
  });

  it("shows a not-found page for unknown routes", () => {
    renderApp("/nope");
    expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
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
    expect(screen.getByRole("link", { name: "Back to the app" })).toHaveAttribute(
      "href",
      "/reports?q=elm",
    );
  });

  it.each(["//evil.example.com", "/\\evil.example.com", "https://evil.example.com"])(
    "ignores a next parameter that leaves the app: %s",
    (next) => {
      renderApp(`/login?${new URLSearchParams({ next })}`);
      expect(screen.getByRole("link", { name: "Back to the app" })).toHaveAttribute(
        "href",
        "/reports",
      );
    },
  );
});
