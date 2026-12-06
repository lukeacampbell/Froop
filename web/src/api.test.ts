// WEB-T11 criterion 3.
import { describe, expect, it, vi } from "vitest";
import { ApiError, createApi, pathWith } from "./api";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function setup(response: Response, token: string | null = "access-token-1") {
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => response.clone());
  const onUnauthorized = vi.fn();
  const api = createApi({
    baseUrl: "https://api.example.test",
    getAccessToken: async () => token,
    onUnauthorized,
    fetch: fetchMock as unknown as typeof fetch,
  });
  return { api, fetchMock, onUnauthorized };
}

describe("criterion 3: the access token and 401", () => {
  it("sends the access token with every request", async () => {
    const { api, fetchMock } = setup(json(200, { ok: true }));
    await api.getMe();
    await api.request("post", "/uploads", { regenerate: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    for (const [url, init] of fetchMock.mock.calls) {
      expect(String(url).startsWith("https://api.example.test/")).toBe(true);
      expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer access-token-1");
    }
    expect(fetchMock.mock.calls[0][0]).toBe("https://api.example.test/me");
    expect(fetchMock.mock.calls[1][1]?.method).toBe("POST");
    expect(fetchMock.mock.calls[1][1]?.body).toBe(JSON.stringify({ regenerate: true }));
  });

  it("never puts the token in the URL", async () => {
    const { api, fetchMock } = setup(json(200, {}));
    await api.getMe();
    expect(String(fetchMock.mock.calls[0][0])).not.toContain("access-token-1");
  });

  it("sends the student to sign in when the API answers 401", async () => {
    const { api, onUnauthorized } = setup(json(401, { error: { code: "unauthorized", message: "x" } }));
    await expect(api.getMe()).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("sends the student to sign in, without calling the API, when there is no token", async () => {
    const { api, fetchMock, onUnauthorized } = setup(json(200, {}), null);
    await expect(api.getMe()).rejects.toBeInstanceOf(ApiError);
    expect(fetchMock).not.toHaveBeenCalled();
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("turns other errors into ApiError without signing the student out", async () => {
    const { api, onUnauthorized } = setup(json(404, { error: { code: "not_found", message: "No such match." } }));
    await expect(api.getMe()).rejects.toMatchObject({ status: 404, code: "not_found", message: "No such match." });
    expect(onUnauthorized).not.toHaveBeenCalled();
  });
});

describe("extra headers", () => {
  it("sends a caller's header, and never lets it replace the token", async () => {
    const { api, fetchMock } = setup(json(202, { requestId: "k" }));
    await api.request("post", "/matches/{postingKey}/regenerate", undefined, {
      "Idempotency-Key": "k",
      Authorization: "Bearer someone-else",
    });
    const headers = fetchMock.mock.calls[0][1]?.headers as Record<string, string>;
    expect(headers["Idempotency-Key"]).toBe("k");
    expect(headers.Authorization).toBe("Bearer access-token-1");
  });
});

describe("pathWith: filling a path's placeholders", () => {
  it("fills and URL-encodes each value", () => {
    expect(pathWith("/subscriptions/{sourceId}", { sourceId: "jobicy.engineering" })).toBe("/subscriptions/jobicy.engineering");
    expect(pathWith("/subscriptions/{sourceId}", { sourceId: "a/b c" })).toBe("/subscriptions/a%2Fb%20c");
  });

  it("refuses a missing value instead of sending the placeholder", () => {
    expect(() => pathWith("/subscriptions/{sourceId}", {})).toThrow("{sourceId}");
  });
});
