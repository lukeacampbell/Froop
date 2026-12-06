// WEB-T13 criteria 1 to 5, at the level of the rendered screen.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api } from "../api";
import { ApiError } from "../api";
import type { components } from "../api-types.gen";
import { Sources } from "./Sources";

type Source = components["schemas"]["SourceOut"];

function feed(overrides: Partial<Source> = {}): Source {
  return {
    sourceId: "jobicy.engineering",
    displayName: "Jobicy engineering",
    provider: "jobicy",
    visibility: "catalog",
    subscribed: false,
    lastSuccessAt: "2026-12-06T17:17:00Z",
    lastErrorCode: null,
    ...overrides,
  };
}

/** A fake API: GET /sources answers with `source`; other calls go to `onWrite`. */
function fakeApi(source: Source | Error, onWrite: (method: string, path: string) => Promise<unknown> = async () => null) {
  const request = vi.fn(async (method: string, path: string) => {
    if (method === "get" && path === "/sources") {
      if (source instanceof Error) throw source;
      return { catalog: [source], private: [] };
    }
    return onWrite(method, path);
  });
  return { api: { request, getMe: vi.fn() } as unknown as Api, request };
}

afterEach(cleanup);

describe("criterion 1: the one feed, its subscription, last check, and last error", () => {
  it("shows the name, the subscription state, and when it was last checked", async () => {
    const { api, request } = fakeApi(feed({ subscribed: true }));
    render(<Sources api={api} />);
    const card = await screen.findByRole("article", { name: "Jobicy engineering" });
    expect(within(card).getByText("Subscribed")).toBeTruthy();
    expect(card.querySelector("time")?.getAttribute("dateTime")).toBe("2026-12-06T17:17:00Z");
    expect(within(card).queryByText("Last error")).toBeNull();
    expect(request).toHaveBeenCalledWith("get", "/sources");
  });

  it("shows the last error when there is one", async () => {
    render(<Sources api={fakeApi(feed({ lastErrorCode: "feed_unavailable" })).api} />);
    const card = await screen.findByRole("article", { name: "Jobicy engineering" });
    expect(within(card).getByText("Last error")).toBeTruthy();
    expect(within(card).getByText("feed_unavailable")).toBeTruthy();
  });

  it("says the feed hasn't been checked before its first successful poll", async () => {
    render(<Sources api={fakeApi(feed({ lastSuccessAt: null })).api} />);
    const card = await screen.findByRole("article", { name: "Jobicy engineering" });
    expect(within(card).getByText("Not checked yet")).toBeTruthy();
    expect(card.querySelector("time")).toBeNull();
  });

  it("shows an error and a way to try again when GET /sources fails", async () => {
    let fail = true;
    const request = vi.fn(async () => {
      if (fail) throw new ApiError(500, "internal_error", "Something went wrong.");
      return { catalog: [feed()], private: [] };
    });
    render(<Sources api={{ request, getMe: vi.fn() } as unknown as Api} />);
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't load");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("article", { name: "Jobicy engineering" })).toBeTruthy();
  });
});

describe("criterion 2: listings come from Jobicy", () => {
  it("says so, with a link to Jobicy", async () => {
    render(<Sources api={fakeApi(feed()).api} />);
    await screen.findByRole("article");
    expect(screen.getAllByText(/Listings come from Jobicy/i).length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Jobicy" }).getAttribute("href")).toBe("https://jobicy.com");
  });
});

describe("criterion 3: subscribe and unsubscribe without a reload", () => {
  it("subscribes with POST and shows the new state", async () => {
    const { api, request } = fakeApi(feed({ subscribed: false }));
    render(<Sources api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Subscribe" }));
    expect(await screen.findByRole("button", { name: "Unsubscribe" })).toBeTruthy();
    expect(screen.getByText("Subscribed")).toBeTruthy();
    expect(request).toHaveBeenCalledWith("post", "/subscriptions/jobicy.engineering");
    expect(request).toHaveBeenCalledTimes(2); // GET once, POST once: no reload
  });

  it("unsubscribes with DELETE and shows the new state", async () => {
    const { api, request } = fakeApi(feed({ subscribed: true }));
    render(<Sources api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Unsubscribe" }));
    expect(await screen.findByRole("button", { name: "Subscribe" })).toBeTruthy();
    expect(screen.getByText("Not subscribed")).toBeTruthy();
    expect(request).toHaveBeenCalledWith("delete", "/subscriptions/jobicy.engineering");
  });

  it("disables the button while a request is out, so a second click sends nothing", async () => {
    let finish!: (value: unknown) => void;
    const { api, request } = fakeApi(feed(), () => new Promise((resolve) => (finish = resolve)));
    render(<Sources api={api} />);
    const button = await screen.findByRole("button", { name: "Subscribe" });
    fireEvent.click(button);
    await waitFor(() => expect((button as HTMLButtonElement).disabled).toBe(true));
    fireEvent.click(button);
    expect(request).toHaveBeenCalledTimes(2);
    finish(null);
    expect(await screen.findByRole("button", { name: "Unsubscribe" })).toBeTruthy();
  });

  it("keeps the old state and shows an error when the change fails", async () => {
    const { api } = fakeApi(feed(), async () => {
      throw new ApiError(500, "internal_error", "Something went wrong.");
    });
    render(<Sources api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Subscribe" }));
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't subscribe");
    expect(screen.getByRole("button", { name: "Subscribe" })).toBeTruthy();
    expect(screen.getByText("Not subscribed")).toBeTruthy();
  });
});

describe("criterion 4: a 409 means already subscribed", () => {
  it("shows already subscribed, not an error, and the subscribed state", async () => {
    const { api } = fakeApi(feed({ subscribed: false }), async () => {
      throw new ApiError(409, "already_subscribed", "You are already subscribed to this source.");
    });
    render(<Sources api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Subscribe" }));
    expect((await screen.findByRole("status")).textContent).toBe("You're already subscribed.");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Unsubscribe" })).toBeTruthy();
  });
});

describe("criterion 5: no add, delete, or refresh", () => {
  it("offers only subscribe or unsubscribe, and no text field", async () => {
    render(<Sources api={fakeApi(feed()).api} />);
    await screen.findByRole("article");
    const buttons = screen.getAllByRole("button").map((b) => b.textContent);
    expect(buttons).toEqual(["Subscribe"]);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.queryByText(/refresh|add a board|delete/i)).toBeNull();
  });
});
