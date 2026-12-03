// WEB-T11 criteria 1, 2, and 6, against the real oidc-client-ts with a fake token endpoint.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createAuth } from "./auth";
import type { Config } from "./config";

const config: Config = {
  apiUrl: "https://api.example.test",
  cognitoAuthority: "https://idp.example.test/pool-1",
  cognitoClientId: "client-1",
  cognitoDomain: "froop.auth.example.test",
};

const metadata = {
  issuer: config.cognitoAuthority,
  authorization_endpoint: "https://froop.auth.example.test/oauth2/authorize",
  token_endpoint: "https://froop.auth.example.test/oauth2/token",
};

const ACCESS = "access-token-abc";

function base64Url(value: unknown) {
  return btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fakeIdToken() {
  const now = Math.floor(Date.now() / 1000);
  const payload = { iss: config.cognitoAuthority, aud: config.cognitoClientId, sub: "user-1", iat: now, exp: now + 3600 };
  return `${base64Url({ alg: "none", typ: "JWT" })}.${base64Url(payload)}.sig`;
}

function setup() {
  const navigate = vi.fn();
  const auth = createAuth(config, { navigate, settings: { metadata } });
  return { auth, navigate };
}

/** Sign in up to the redirect, then come back from the hosted UI with a code. */
async function signInAndReturn(returnTo: string) {
  const first = setup();
  await first.auth.signIn(returnTo);
  const authorizeUrl = new URL(first.navigate.mock.calls[0][0] as string);
  const state = authorizeUrl.searchParams.get("state")!;
  window.history.replaceState(null, "", `/?code=one-time-code&state=${encodeURIComponent(state)}`);
  // A reload: the dashboard starts again with a new auth object.
  const second = setup();
  return { ...second, authorizeUrl };
}

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  window.sessionStorage.clear();
  window.history.replaceState(null, "", "/");
  fetchMock = vi.fn(async () =>
    new Response(
      JSON.stringify({ access_token: ACCESS, id_token: fakeIdToken(), token_type: "Bearer", expires_in: 3600, scope: "openid email" }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("criterion 1: sign in through the hosted UI and come back", () => {
  it("has no token before sign-in", async () => {
    expect(await setup().auth.getAccessToken()).toBeNull();
  });

  it("sends the student to the hosted UI", async () => {
    const { auth, navigate } = setup();
    await auth.signIn("#/settings");
    expect(navigate).toHaveBeenCalledTimes(1);
    const url = new URL(navigate.mock.calls[0][0] as string);
    expect(url.origin + url.pathname).toBe(metadata.authorization_endpoint);
    expect(url.searchParams.get("client_id")).toBe("client-1");
    expect(url.searchParams.get("redirect_uri")).toBe(`${window.location.origin}/`);
  });

  it("comes back signed in, on the screen the student was on", async () => {
    const { auth } = await signInAndReturn("#/settings");
    expect(auth.isCallback()).toBe(true);
    expect(await auth.completeSignIn()).toBe("#/settings");
    expect(await auth.getAccessToken()).toBe(ACCESS);
    expect(auth.isCallback()).toBe(false);
  });

  it("finishes sign-in once when the page starts twice, as React's StrictMode does", async () => {
    const { auth } = await signInAndReturn("#/settings");
    // Both calls arrive before the first one has finished.
    const results = await Promise.all([auth.completeSignIn(), auth.completeSignIn()]);
    expect(results).toEqual(["#/settings", "#/settings"]);
    // The one-time code is exchanged once.
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(await auth.getAccessToken()).toBe(ACCESS);
  });
});

describe("criterion 2: authorization code flow with PKCE, and no token in a URL", () => {
  it("asks for a code, with an S256 challenge", async () => {
    const { auth, navigate } = setup();
    await auth.signIn("#/matches");
    const params = new URL(navigate.mock.calls[0][0] as string).searchParams;
    expect(params.get("response_type")).toBe("code");
    expect(params.get("code_challenge_method")).toBe("S256");
    expect(params.get("code_challenge")).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(params.get("scope")).toBe("openid email");
  });

  it("exchanges the code with the PKCE verifier and no client secret", async () => {
    const { auth } = await signInAndReturn("#/matches");
    await auth.completeSignIn();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe(metadata.token_endpoint);
    const body = new URLSearchParams(String(init.body));
    expect(body.get("grant_type")).toBe("authorization_code");
    expect(body.get("code")).toBe("one-time-code");
    expect(body.get("code_verifier")).toMatch(/^[A-Za-z0-9_.~-]{43,128}$/);
    expect(body.has("client_secret")).toBe(false);
  });

  it("never puts a token in a URL", async () => {
    const { auth, authorizeUrl } = await signInAndReturn("#/matches");
    expect(authorizeUrl.searchParams.has("access_token")).toBe(false);
    expect(authorizeUrl.searchParams.get("response_type")).not.toContain("token");
    await auth.completeSignIn();
    expect(window.location.href).not.toContain(ACCESS);
    // The one-time code and state are taken out of the address bar too.
    expect(window.location.search).toBe("");
  });
});

describe("criterion 6: sign out", () => {
  it("clears the tokens and goes to the hosted UI's sign-out", async () => {
    const { auth, navigate } = await signInAndReturn("#/matches");
    await auth.completeSignIn();
    expect(JSON.stringify({ ...window.sessionStorage })).toContain(ACCESS);

    await auth.signOut();

    expect(await auth.getAccessToken()).toBeNull();
    expect(JSON.stringify({ ...window.sessionStorage })).not.toContain(ACCESS);
    const url = new URL(navigate.mock.calls.at(-1)![0] as string);
    expect(url.origin + url.pathname).toBe("https://froop.auth.example.test/logout");
    expect(url.searchParams.get("client_id")).toBe("client-1");
    expect(url.searchParams.get("logout_uri")).toBe(`${window.location.origin}/`);
  });
});
