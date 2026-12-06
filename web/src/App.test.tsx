// WEB-T11 criteria 1, 4, 5, and 6 at the level of the rendered dashboard.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Api } from "./api";
import { ApiError } from "./api";
import { App } from "./App";
import type { Auth } from "./auth";

function fakeAuth(overrides: Partial<Auth> = {}): Auth {
  return {
    getAccessToken: vi.fn(async () => "token"),
    isCallback: vi.fn(() => false),
    completeSignIn: vi.fn(async () => ""),
    signIn: vi.fn(async () => undefined),
    signOut: vi.fn(async () => undefined),
    ...overrides,
  };
}

function fakeApi(getMe: Api["getMe"] = vi.fn(async () => ({}))): Api {
  return { getMe, request: vi.fn(async () => ({})) };
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
});

afterEach(cleanup);

describe("criterion 1: a student who isn't signed in", () => {
  it("is sent to sign in, with the screen they asked for, and sees no screen", async () => {
    window.location.hash = "#/settings";
    const auth = fakeAuth({ getAccessToken: vi.fn(async () => null) });
    const api = fakeApi();
    render(<App auth={auth} api={api} />);
    await waitFor(() => expect(auth.signIn).toHaveBeenCalledWith("#/settings"));
    expect(api.getMe).not.toHaveBeenCalled();
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("returns to that screen after signing in", async () => {
    window.history.replaceState(null, "", "/?code=abc&state=xyz");
    const auth = fakeAuth({ isCallback: vi.fn(() => true), completeSignIn: vi.fn(async () => "#/sources") });
    render(<App auth={auth} api={fakeApi()} />);
    expect(await screen.findByRole("heading", { name: "Sources" })).toBeTruthy();
    expect(auth.completeSignIn).toHaveBeenCalledTimes(1);
    expect(auth.signIn).not.toHaveBeenCalled();
  });
});

describe("criterion 4: GET /me before any screen", () => {
  it("shows no screen until GET /me has answered", async () => {
    let finish!: (value: unknown) => void;
    const getMe = vi.fn(() => new Promise<unknown>((resolve) => (finish = resolve)));
    render(<App auth={fakeAuth()} api={fakeApi(getMe)} />);
    await waitFor(() => expect(getMe).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("heading")).toBeNull();
    expect(screen.queryByRole("navigation")).toBeNull();
    await act(async () => finish({}));
    expect(await screen.findByRole("heading", { name: "Matches" })).toBeTruthy();
  });

  it("calls GET /me on every load", async () => {
    const getMe = vi.fn(async () => ({}));
    for (let load = 1; load <= 3; load += 1) {
      render(<App auth={fakeAuth()} api={fakeApi(getMe)} />);
      await screen.findByRole("heading");
      expect(getMe).toHaveBeenCalledTimes(load);
      cleanup();
    }
  });

  it("shows an error, and no screen, when GET /me fails", async () => {
    const getMe = vi.fn(async () => {
      throw new ApiError(500, "internal_error", "Something went wrong.");
    });
    render(<App auth={fakeAuth()} api={fakeApi(getMe)} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("heading")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(getMe).toHaveBeenCalledTimes(2));
  });

  it("waits for sign-in, without an error, when GET /me answers 401", async () => {
    const getMe = vi.fn(async () => {
      throw new ApiError(401, "unauthorized", "Sign in to continue.");
    });
    render(<App auth={fakeAuth()} api={fakeApi(getMe)} />);
    await waitFor(() => expect(screen.getByRole("status").textContent).toContain("sign in"));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("criterion 5: five screens on hash routes", () => {
  const screens: [string, string][] = [
    ["#/resume", "Resume"],
    ["#/sources", "Sources"],
    ["#/matches", "Matches"],
    ["#/matches/jobicy.123", "Match"],
    ["#/settings", "Settings"],
  ];

  it.each(screens)("loading the page on %s shows %s, and reloading shows it again", async (hash, name) => {
    for (let load = 0; load < 2; load += 1) {
      window.location.hash = hash;
      render(<App auth={fakeAuth()} api={fakeApi()} />);
      expect(await screen.findByRole("heading", { name })).toBeTruthy();
      expect(window.location.hash).toBe(hash);
      cleanup();
    }
  });

  it("passes the posting key to the Match screen", async () => {
    window.location.hash = "#/matches/jobicy.123";
    const api = fakeApi();
    render(<App auth={fakeAuth()} api={api} />);
    await waitFor(() => expect(api.request).toHaveBeenCalledWith("get", "/matches/jobicy.123"));
  });

  it("changes screen when the hash changes, without a reload", async () => {
    window.location.hash = "#/matches";
    const getMe = vi.fn(async () => ({}));
    render(<App auth={fakeAuth()} api={fakeApi(getMe)} />);
    await screen.findByRole("heading", { name: "Matches" });
    await act(async () => {
      window.location.hash = "#/settings";
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    });
    expect(await screen.findByRole("heading", { name: "Settings" })).toBeTruthy();
    expect(getMe).toHaveBeenCalledTimes(1);
  });

  it("links to every screen with a hash link", async () => {
    render(<App auth={fakeAuth()} api={fakeApi()} />);
    await screen.findByRole("heading");
    const links = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
    expect(links).toEqual(["#/matches", "#/resume", "#/sources", "#/settings"]);
  });
});

describe("criterion 6: the Sign out button", () => {
  it("signs the student out", async () => {
    const auth = fakeAuth();
    render(<App auth={auth} api={fakeApi()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(auth.signOut).toHaveBeenCalledTimes(1);
  });
});
