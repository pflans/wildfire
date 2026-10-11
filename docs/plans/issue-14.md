# Frontend project setup: React + TypeScript + Vite shell
status: approved
audit: not required (no report generation, grounding, or template change)
issue: #14 (epic #22, milestone "Report Management App")

## Open questions (defaults taken)
- **Q1. Auth before #12.** The backend has no login, session, or "current user" endpoint yet (#12 picks the approach). **Default:** the frontend gets the plumbing that does not depend on #12's choice: the API client sends same-origin cookies, any `401` from `/api/v1` sends the user to `/login?next=<current path>`, and `/login` is a placeholder page that says sign-in arrives with #12. An `AuthProvider` exposes `user` (always `null` for now) so #12 only fills it in. No fake login form.
- **Q2. Production serving.** D1 says Flask serves the build. **Default:** include it here, since it is small and lets "runs locally against the backend" work without the dev server: a `spa` module registers the client routes (`/reports`, `/batches`, `/jobs`, `/login`, and their sub-paths) and `/assets/<path>` from `frontend/dist`. Legacy `/`, `/sync`, etc. keep their routes; `/api/` and `/files/` are never shadowed. If `frontend/dist` is missing, those routes return 404 with a hint to run `npm run build`.

## Goal
A runnable frontend in `frontend/` that the feature issues (#15 to #19) build on, per architecture D1 and the #14 row of `docs/architecture/report-management-app.md`, and the design system in `docs/ux/design-system.md`.

## Out of scope
- Any real screen (reports list, detail, editor, progress, history: #15 to #19).
- Backend auth, roles, or a session endpoint (#12).
- CI jobs for Node (#20 is closed; adding a frontend job is a follow-up), Docker changes (#21).
- The batch picker and search behaviour (rendered as static shell elements; #15 wires them).

## Design

### Layout
```
frontend/
  package.json, package-lock.json, tsconfig*.json, vite.config.ts, eslint.config.js, .prettierrc.json
  index.html
  src/
    main.tsx              router + providers
    App.tsx               route table
    api/schema.d.ts       generated from the OpenAPI spec (committed)
    api/client.ts         openapi-fetch client, 401 middleware, ApiError
    auth/AuthProvider.tsx user state (null until #12), onUnauthorized redirect
    layout/AppShell.tsx   top bar + nav rail + <Outlet/>
    pages/                Placeholder pages: Reports, Batches, Jobs, Login, NotFound
    styles/design-system.css  tokens and components ported from docs/ux/wireframes/wireframe.css
    test/setup.ts
spa.py                    Flask: serve frontend/dist for client routes
scripts/dump_openapi.py   write the spec to frontend/openapi.json without running a server
```

### Stack
- Vite 8, React 19, TypeScript 5.9 (strict; pinned below 6 because openapi-typescript 7 needs `typescript@^5`), React Router 8 (data router, `createBrowserRouter`).
- Typed client: `openapi-typescript` generates `src/api/schema.d.ts` from `frontend/openapi.json`; `openapi-fetch` makes the calls. `npm run gen:api` runs `scripts/dump_openapi.py` (uses `create_app` + flask-smorest's `api.spec.to_dict()`) then `openapi-typescript`. Both the spec and the generated types are committed so the frontend builds without Python. `npm run check:api` fails if the committed types are stale.
- Fonts: `@fontsource-variable/roboto` and `@fontsource-variable/roboto-mono` (no font service).
- Lint: ESLint 9 flat config with `typescript-eslint`, `eslint-plugin-react-hooks`, `eslint-plugin-react-refresh`. Format: Prettier. Tests: Vitest + jsdom + Testing Library.
- Dev: `npm run dev` on port 5173, proxying `/api`, `/files`, and `/report.pdf` to Flask on `http://127.0.0.1:5050` (override with `VITE_BACKEND_URL`).

### Shell and placeholder
- Top bar, nav rail (Reports, Batches, Jobs) and page header use the design-system classes. The nav item for the current route is `active` (`NavLink`).
- `/` redirects to `/reports`. Each nav page is a placeholder card. The Reports placeholder calls `GET /api/v1/health` through the typed client and shows "API connected" or the error inline, which proves the dev proxy and the client work.

### Flask
- `spa.register(app, dist_dir)` from `create_app()`. `index.html` is sent with `Cache-Control: no-cache`; hashed assets are cacheable.

## Done criteria
1. `cd frontend && npm ci && npm run dev` with `python app.py` running shows the shell and "API connected" at `http://localhost:5173/reports`.
2. `npm run build` then `python app.py` serves the same app at `http://127.0.0.1:5050/reports`; `/`, `/api/v1/health` and `/files/...` behave as before.
3. `npm run lint`, `npm run format:check`, `npm run typecheck`, `npm test` and `npm run check:api` pass.
4. Unit tests cover: nav highlights the current route; the health card shows connected and error states; a 401 from the client redirects to `/login?next=...`.
5. Python tests cover `spa.py`: client routes return `index.html` when the build exists, 404 when not; `/api/v1/...` and `/` are not shadowed. Existing tests pass.
6. README has a "Frontend" section with the dev setup, scripts, and how to regenerate the client.
