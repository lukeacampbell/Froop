// WEB-T14 criterion 1: the Matches screen.
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api } from "../api";
import { ApiError } from "../api";
import { Matches } from "./Matches";

const item = (n: number, extra = {}) => ({
  postingKey: `jobicy.${n}`,
  title: `Engineer ${n}`,
  company: `Company ${n}`,
  location: "Remote",
  createdAt: `2026-12-0${n}T10:00:00.000Z`,
  appliedAt: null,
  renderStatus: "rendered",
  ...extra,
});

/** Pages by cursor: undefined is the first page. */
function fakeApi(pages: Record<string, unknown>) {
  const request = vi.fn(async (_method: string, path: string) => {
    const cursor = new URLSearchParams(path.split("?")[1] ?? "").get("cursor") ?? "first";
    const page = pages[cursor];
    if (page instanceof Error) throw page;
    return page;
  });
  return { api: { request, getMe: vi.fn() } as unknown as Api, request };
}

const titles = () => within(screen.getByRole("list", { name: "Your matches" })).getAllByRole("link").map((a) => a.textContent);

afterEach(cleanup);

describe("criterion 1: newest first, more on request until there are none left", () => {
  it("lists the first page in the API's order, newest first", async () => {
    const { api, request } = fakeApi({ first: { items: [item(3), item(2)], nextCursor: null } });
    render(<Matches api={api} />);
    await screen.findByRole("list", { name: "Your matches" });
    expect(titles()).toEqual(["Engineer 3", "Engineer 2"]);
    expect(request).toHaveBeenCalledWith("get", "/matches");
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("loads the next page with the cursor, appends it, and stops when there is no cursor", async () => {
    const { api, request } = fakeApi({
      first: { items: [item(5), item(4)], nextCursor: "c/1+=" },
      "c/1+=": { items: [item(3), item(2)], nextCursor: "c2" },
      c2: { items: [item(1)] },
    });
    render(<Matches api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    await screen.findByText("Engineer 3");
    expect(request).toHaveBeenLastCalledWith("get", "/matches?cursor=c%2F1%2B%3D");
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    await screen.findByText("Engineer 1");
    expect(titles()).toEqual(["Engineer 5", "Engineer 4", "Engineer 3", "Engineer 2", "Engineer 1"]);
    expect(screen.queryByRole("button", { name: "Show more" })).toBeNull();
  });

  it("links each match to its own screen and shows applied and resume state", async () => {
    const { api } = fakeApi({ first: { items: [item(1, { appliedAt: "2026-12-05T00:00:00Z", renderStatus: "pending" })] } });
    render(<Matches api={api} />);
    const link = await screen.findByRole("link", { name: "Engineer 1" });
    expect(link.getAttribute("href")).toBe("#/matches/jobicy.1");
    expect(screen.getByText("Resume being made")).toBeTruthy();
    expect(screen.getByText(/Applied/)).toBeTruthy();
  });

  it("says so when there are no matches", async () => {
    render(<Matches api={fakeApi({ first: { items: [] } }).api} />);
    expect(await screen.findByText(/No matches yet/)).toBeTruthy();
  });

  it("keeps the loaded matches and offers to retry when a later page fails", async () => {
    const { api } = fakeApi({
      first: { items: [item(2)], nextCursor: "c" },
      c: new ApiError(500, "internal_error", "x"),
    });
    render(<Matches api={api} />);
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't load");
    expect(titles()).toEqual(["Engineer 2"]);
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});
