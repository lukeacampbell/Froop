// WEB-T16 criterion 3: the build carries its commit, and the deploy checks CloudFront serves it.
import { describe, expect, it, vi } from "vitest";
import { checkServedVersion, versionFile, versionPlugin } from "../scripts/served-version.mjs";

const COMMIT = "0123456789abcdef0123456789abcdef01234567";

function answers(...replies: Array<{ status?: number; commit?: unknown } | Error>) {
  const fetchImpl = vi.fn(async () => {
    const reply = replies.shift()!;
    if (reply instanceof Error) throw reply;
    const status = reply.status ?? 200;
    return { ok: status < 400, status, json: async () => ({ commit: reply.commit }) };
  });
  return fetchImpl;
}

const quiet = { sleep: async () => {}, waitMs: 0 };

describe("the build's version.json", () => {
  it("names the commit GitHub Actions built", () => {
    expect(JSON.parse(versionFile({ GITHUB_SHA: COMMIT }))).toEqual({ commit: COMMIT });
  });

  it("says local outside CI", () => {
    expect(JSON.parse(versionFile({}))).toEqual({ commit: "local" });
  });

  it("is added to the build by the Vite plugin", () => {
    const emitFile = vi.fn();
    const plugin = versionPlugin({ GITHUB_SHA: COMMIT });
    expect(plugin.apply).toBe("build");
    (plugin.generateBundle as unknown as (this: { emitFile: typeof emitFile }) => void).call({ emitFile });
    expect(emitFile).toHaveBeenCalledWith({ type: "asset", fileName: "version.json", source: versionFile({ GITHUB_SHA: COMMIT }) });
  });
});

describe("checking what CloudFront serves", () => {
  it("passes when the served version.json names the new commit", async () => {
    const fetchImpl = answers({ commit: COMMIT });
    await expect(checkServedVersion({ siteUrl: "https://d1.cloudfront.net/", expected: COMMIT, fetchImpl, ...quiet })).resolves.toBe(1);
    expect(fetchImpl).toHaveBeenCalledWith("https://d1.cloudfront.net/version.json", { cache: "no-store", signal: expect.anything() });
  });

  it("waits through the old build, an error status, and a failed request", async () => {
    const fetchImpl = answers({ commit: "old" }, { status: 503 }, new Error("reset"), { commit: COMMIT });
    const sleep = vi.fn(async () => {});
    await expect(checkServedVersion({ siteUrl: "https://d1.cloudfront.net", expected: COMMIT, fetchImpl, sleep, waitMs: 7 })).resolves.toBe(4);
    expect(sleep).toHaveBeenCalledTimes(3);
    expect(sleep).toHaveBeenCalledWith(7);
  });

  it("fails once the reads run out while the old build is still served", async () => {
    const fetchImpl = answers({ commit: "old" }, { commit: "old" }, { commit: "old" });
    await expect(
      checkServedVersion({ siteUrl: "https://d1.cloudfront.net", expected: COMMIT, fetchImpl, attempts: 3, ...quiet }),
    ).rejects.toThrow(`still serves commit "old", not commit ${COMMIT}`);
    expect(fetchImpl).toHaveBeenCalledTimes(3);
  });

  it("refuses to run without a URL or a commit", async () => {
    const fetchImpl = answers();
    await expect(checkServedVersion({ siteUrl: "", expected: COMMIT, fetchImpl, ...quiet })).rejects.toThrow("usage");
    await expect(checkServedVersion({ siteUrl: "https://d1.cloudfront.net", expected: undefined, fetchImpl, ...quiet })).rejects.toThrow("usage");
    expect(fetchImpl).not.toHaveBeenCalled();
  });
});
