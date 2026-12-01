import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, setWorkspaceId } from "./api";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
}

describe("api client", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    fetchMock.mockReset();
    setWorkspaceId(null);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("sends credentials and the selected workspace header", async () => {
    setWorkspaceId("ws-1");
    fetchMock.mockResolvedValueOnce(json(200, { ok: true }));
    await api("/contacts", { query: { q: "ann", status: "", page: 2 } });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/v1/contacts?q=ann&page=2"); // empty params are dropped
    expect(init.credentials).toBe("include");
    expect(init.headers["X-Workspace-Id"]).toBe("ws-1");
  });

  it("omits the workspace header for auth/public calls", async () => {
    setWorkspaceId("ws-1");
    fetchMock.mockResolvedValueOnce(json(200, {}));
    await api("/public/plans", { noWorkspace: true });
    expect(fetchMock.mock.calls[0][1].headers["X-Workspace-Id"]).toBeUndefined();
  });

  it("parses structured errors into ApiError", async () => {
    fetchMock.mockResolvedValueOnce(json(402, { detail: { code: "limit_exceeded", message: "Monthly limit reached", details: { metric: "emails_sent" } } }));
    const err = await api("/campaigns/x/launch", { method: "POST", body: {} }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 402, code: "limit_exceeded", message: "Monthly limit reached", details: { metric: "emails_sent" } });
  });

  it("surfaces validation field errors", async () => {
    fetchMock.mockResolvedValueOnce(json(422, { detail: { code: "validation_error", message: "Field required", errors: [{ field: "name", message: "Field required" }] } }));
    const err = (await api("/campaigns", { method: "POST", body: {} }).catch((e) => e)) as ApiError;
    expect(err.fieldErrors).toEqual([{ field: "name", message: "Field required" }]);
  });

  it("refreshes the session once on 401 and retries the request", async () => {
    fetchMock
      .mockResolvedValueOnce(json(401, { detail: { code: "unauthorized", message: "expired" } }))
      .mockResolvedValueOnce(json(200, {})) // POST /auth/refresh
      .mockResolvedValueOnce(json(200, { items: [] }));
    await expect(api("/contacts")).resolves.toEqual({ items: [] });
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual(["/api/v1/contacts", "/api/v1/auth/refresh", "/api/v1/contacts"]);
  });

  it("does not try to refresh on a failed login", async () => {
    fetchMock.mockResolvedValueOnce(json(401, { detail: { code: "unauthorized", message: "Incorrect email or password" } }));
    await expect(api("/auth/login", { method: "POST", body: {} })).rejects.toMatchObject({ message: "Incorrect email or password" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("hides raw server errors behind a friendly message", async () => {
    fetchMock.mockResolvedValueOnce(new Response("Traceback...", { status: 500 }));
    await expect(api("/contacts")).rejects.toMatchObject({ status: 500, message: "Something went wrong on our side. Please try again." });
  });

  it("returns undefined for 204", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await expect(api("/icps/1", { method: "DELETE" })).resolves.toBeUndefined();
  });
});
