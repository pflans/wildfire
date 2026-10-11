import createClient, { type Middleware } from "openapi-fetch";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type ApiErrorBody = Schemas["ErrorBody"];

/** A non-2xx response from /api/v1, carrying the API's stable error code (see README, "JSON API"). */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;

  constructor(status: number, body?: Partial<ApiErrorBody>) {
    super(body?.message || `Request failed with HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = body?.code || "unknown_error";
    this.details = body?.details;
  }
}

type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;

/** Called on every 401 from the API (the session expired or the user never signed in). */
export function setUnauthorizedHandler(handler: UnauthorizedHandler): () => void {
  unauthorizedHandler = handler;
  return () => {
    if (unauthorizedHandler === handler) unauthorizedHandler = null;
  };
}

const unauthorizedMiddleware: Middleware = {
  onResponse({ response }) {
    if (response.status === 401) unauthorizedHandler?.();
  },
};

// Look fetch up per request (not once at import), so tests and polyfills can replace it.
const lateFetch: typeof fetch = (...args) => globalThis.fetch(...args);

export function createApiClient(fetchImpl: typeof fetch = lateFetch) {
  const client = createClient<paths>({
    // Same origin as the app (architecture D1): the Vite proxy in development, Flask in production.
    // An absolute base keeps Request() happy outside the browser (tests).
    baseUrl: globalThis.location?.origin ?? "",
    // Session cookies (#12) are sent because the API is same-origin.
    credentials: "same-origin",
    fetch: fetchImpl,
  });
  client.use(unauthorizedMiddleware);
  return client;
}

export const api = createApiClient();

type FetchResult<T> = { data?: T; error?: unknown; response: Response };

/** Return `data` from an openapi-fetch result, or throw an ApiError for an error response. */
export function unwrap<T>({ data, error, response }: FetchResult<T>): T {
  if (error !== undefined || !response.ok) {
    const body = (error as { error?: Partial<ApiErrorBody> } | undefined)?.error;
    throw new ApiError(response.status, body);
  }
  return data as T;
}
