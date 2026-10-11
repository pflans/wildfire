import { describe, expect, it } from "vitest";
import { jsonResponse } from "../test/render";
import { ApiError, createApiClient, setUnauthorizedHandler, unwrap } from "./client";

describe("api client", () => {
  it("returns typed data for a successful response", async () => {
    const api = createApiClient(async () => jsonResponse({ status: "ok", checks: {} }));
    const health = unwrap(await api.GET("/api/v1/health"));
    expect(health.status).toBe("ok");
  });

  it("throws ApiError with the API's error code", async () => {
    const api = createApiClient(async () =>
      jsonResponse(
        { error: { code: "not_found", message: "Report 9 not found", details: { id: 9 } } },
        404,
      ),
    );
    const result = await api.GET("/api/v1/reports/{report_id}", {
      params: { path: { report_id: 9 } },
    });
    expect(() => unwrap(result)).toThrow(ApiError);
    try {
      unwrap(result);
    } catch (error) {
      expect(error).toMatchObject({
        status: 404,
        code: "not_found",
        message: "Report 9 not found",
        details: { id: 9 },
      });
    }
  });

  it("calls the unauthorized handler on 401 only", async () => {
    let status = 401;
    const api = createApiClient(async () => jsonResponse({}, status));
    let calls = 0;
    const remove = setUnauthorizedHandler(() => calls++);
    await api.GET("/api/v1/health");
    status = 503;
    await api.GET("/api/v1/health");
    remove();
    status = 401;
    await api.GET("/api/v1/health");
    expect(calls).toBe(1);
  });
});
