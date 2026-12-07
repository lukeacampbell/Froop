// WEB-T14 criteria 2 to 8: the Match screen.
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api } from "../api";
import { ApiError } from "../api";
import { Match } from "./Match";

const NOW = Date.parse("2026-12-06T12:00:00Z");
const LATER = "2026-12-06T12:15:00Z";
const PAST = "2026-12-06T11:59:00Z";

function match(extra: Record<string, unknown> = {}) {
  return {
    postingKey: "jobicy.1",
    posting: {
      title: "Backend Engineer",
      company: "Acme",
      location: "Remote",
      applyUrl: "https://jobicy.com/jobs/1",
      description: "Build things.\nWith people.",
      attribution: "Jobicy",
    },
    createdAt: "2026-12-05T10:00:00.000Z",
    appliedAt: null,
    renderStatus: "rendered",
    renderReason: null,
    notifyStatus: "sent",
    resume: { generation: 2, url: "https://cdn.test/g2.pdf?sig=a", expiresAt: LATER },
    earlierResumes: [{ generation: 1, url: "https://cdn.test/g1.pdf?sig=a", expiresAt: LATER }],
    regenerating: false,
    ...extra,
  };
}

type Handler = (method: string, path: string, body?: unknown, headers?: Record<string, string>) => Promise<unknown>;

function fakeApi(handler: Handler) {
  const request = vi.fn(handler);
  return { api: { request, getMe: vi.fn() } as unknown as Api, request };
}

function view(handler: Handler, props: Partial<Parameters<typeof Match>[0]> = {}) {
  const fake = fakeApi(handler);
  const open = vi.fn();
  render(<Match api={fake.api} postingKey="jobicy.1" open={open} now={() => NOW} pollMs={5} {...props} />);
  return { ...fake, open };
}

const regenerateCalls = (request: ReturnType<typeof vi.fn>) =>
  request.mock.calls.filter(([m, p]) => m === "post" && p === "/matches/jobicy.1/regenerate");

afterEach(cleanup);

describe("criterion 2: posting details, a link to apply, the delivery state", () => {
  it("shows them", async () => {
    view(async () => match());
    expect(await screen.findByRole("heading", { name: "Backend Engineer" })).toBeTruthy();
    expect(screen.getByText("Acme · Remote")).toBeTruthy();
    expect(screen.getByText(/Build things\./)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Apply for this job" }).getAttribute("href")).toBe("https://jobicy.com/jobs/1");
    expect(screen.getByText("Email sent")).toBeTruthy();
  });

  it("says where the listing came from when the posting has an attribution (WEB-T17)", async () => {
    view(async () => match());
    await screen.findByRole("heading", { name: "Backend Engineer" });
    expect(screen.getByText(/Listing via Jobicy/)).toBeTruthy();
  });

  it("says nothing about the listing's source when attribution is empty (WEB-T17)", async () => {
    view(async () => match({ posting: { ...match().posting, attribution: "" } }));
    await screen.findByRole("heading", { name: "Backend Engineer" });
    expect(screen.queryByText(/Listing via/)).toBeNull();
    expect(screen.queryByText(/Jobicy/)).toBeNull();
  });

  it("asks for the match by its key", async () => {
    const { request } = view(async () => match());
    await screen.findByRole("heading", { name: "Backend Engineer" });
    expect(request).toHaveBeenCalledWith("get", "/matches/jobicy.1");
  });

  it("says a missing match doesn't exist", async () => {
    view(async () => {
      throw new ApiError(404, "not_found", "No such match.");
    });
    expect((await screen.findByRole("alert")).textContent).toContain("doesn't exist");
    // Asking again can't help, so there's no Try again; the way back stays.
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.getByRole("link", { name: "Back to matches" })).toBeTruthy();
  });

  it("offers Try again when the load fails for another reason, and loads on the retry", async () => {
    let fail = true;
    view(async () => {
      if (fail) throw new ApiError(500, "internal_error", "x");
      return match();
    });
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't load this match");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Backend Engineer" })).toBeTruthy();
  });
});

describe("criterion 3: a link only when the resume is rendered", () => {
  it("offers the PDF when rendered", async () => {
    view(async () => match());
    const link = await screen.findByRole("link", { name: "Open resume (PDF)" });
    expect(link.getAttribute("href")).toBe("https://cdn.test/g2.pdf?sig=a");
  });

  it.each([
    ["pending", null, "being made"],
    ["failed", "template_error", "couldn't make"],
    ["skipped", "bank_replaced", "skipped"],
  ])("shows %s with its reason and no link", async (status, reason, words) => {
    view(async () => match({ renderStatus: status, renderReason: reason, resume: null }));
    const text = await screen.findByText(new RegExp(words));
    if (reason) expect(text.textContent).toContain(reason);
    expect(screen.queryByRole("link", { name: "Open resume (PDF)" })).toBeNull();
  });

  it("shows no link when not rendered, even if a link came with the match", async () => {
    view(async () => match({ renderStatus: "failed", renderReason: "template_error" }));
    await screen.findByText(/couldn't make/);
    expect(screen.queryByRole("link", { name: "Open resume (PDF)" })).toBeNull();
  });
});

describe("criterion 4: earlier resumes, each with its own link", () => {
  it("lists them", async () => {
    view(async () =>
      match({ earlierResumes: [1, 0].map((g) => ({ generation: g + 1, url: `https://cdn.test/g${g + 1}.pdf`, expiresAt: LATER })).reverse() }),
    );
    expect((await screen.findByRole("link", { name: "Resume version 1" })).getAttribute("href")).toBe("https://cdn.test/g1.pdf");
    expect(screen.getByRole("link", { name: "Resume version 2" }).getAttribute("href")).toBe("https://cdn.test/g2.pdf");
  });
});

describe("criterion 5: an expired link is replaced, not shown as an error", () => {
  it("lets a link that still works open normally", async () => {
    const { request, open } = view(async () => match());
    const link = await screen.findByRole("link", { name: "Open resume (PDF)" });
    expect(fireEvent.click(link)).toBe(true); // not prevented
    expect(open).not.toHaveBeenCalled();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("asks the API for a fresh link and opens that instead", async () => {
    let first = true;
    const { request, open } = view(async () => {
      if (first) {
        first = false;
        return match({ resume: { generation: 2, url: "https://cdn.test/g2.pdf?sig=old", expiresAt: PAST } });
      }
      return match({ resume: { generation: 2, url: "https://cdn.test/g2.pdf?sig=new", expiresAt: LATER } });
    });
    const link = await screen.findByRole("link", { name: "Open resume (PDF)" });
    expect(fireEvent.click(link)).toBe(false); // the stale link isn't followed
    await waitFor(() => expect(open).toHaveBeenCalledWith("https://cdn.test/g2.pdf?sig=new"));
    expect(request).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("link", { name: "Open resume (PDF)" }).getAttribute("href")).toBe("https://cdn.test/g2.pdf?sig=new");
  });

  it("does the same for an earlier resume", async () => {
    let first = true;
    const { open } = view(async () => {
      const expiresAt = first ? PAST : LATER;
      first = false;
      return match({ earlierResumes: [{ generation: 1, url: `https://cdn.test/g1.pdf?${expiresAt}`, expiresAt }] });
    });
    fireEvent.click(await screen.findByRole("link", { name: "Resume version 1" }));
    await waitFor(() => expect(open).toHaveBeenCalledWith(`https://cdn.test/g1.pdf?${LATER}`));
  });
});

describe("criterion 6: applied and unmark show what the API answered", () => {
  it("marks with PUT and shows the API's time, then unmarks with DELETE", async () => {
    const { request } = view(async (method) => {
      if (method === "put") return { appliedAt: "2026-12-04T09:00:00Z" };
      if (method === "delete") return null;
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Mark as applied" }));
    expect(await screen.findByText(new RegExp(new Date("2026-12-04T09:00:00Z").toLocaleDateString()))).toBeTruthy();
    expect(request).toHaveBeenCalledWith("put", "/matches/jobicy.1/applied");
    fireEvent.click(screen.getByRole("button", { name: "Unmark" }));
    expect(await screen.findByRole("button", { name: "Mark as applied" })).toBeTruthy();
    expect(request).toHaveBeenCalledWith("delete", "/matches/jobicy.1/applied");
  });

  it("keeps the old state when the API fails", async () => {
    view(async (method) => {
      if (method === "put") throw new ApiError(500, "internal_error", "x");
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Mark as applied" }));
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't save");
    expect(screen.getByRole("button", { name: "Mark as applied" })).toBeTruthy();
  });
});

describe("criterion 7: one key per press, reused on retry, and clear messages", () => {
  it("sends a UUID Idempotency-Key, shows the request running, then that it's regenerating", async () => {
    let finish!: (v: unknown) => void;
    const { request } = view((method) => (method === "post" ? new Promise((r) => (finish = r)) : Promise.resolve(match())));
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    expect(await screen.findByRole("button", { name: "Requesting…" })).toBeTruthy();
    const [, , body, headers] = regenerateCalls(request)[0];
    expect(body).toBeUndefined();
    expect(headers?.["Idempotency-Key"]).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    await act(async () => finish({ requestId: headers?.["Idempotency-Key"] }));
    expect(await screen.findByText(/making a new resume/)).toBeTruthy();
  });

  it("uses a new key for each press", async () => {
    const { request } = view(async (method) => {
      if (method === "post") throw new ApiError(409, "render_in_progress", "x");
      return match();
    });
    const button = await screen.findByRole("button", { name: "Regenerate resume" });
    fireEvent.click(button);
    await screen.findByText(/still being made/);
    fireEvent.click(screen.getByRole("button", { name: "Regenerate resume" }));
    await waitFor(() => expect(regenerateCalls(request)).toHaveLength(2));
    const [a, b] = regenerateCalls(request).map((c) => c[3]?.["Idempotency-Key"]);
    expect(a).not.toBe(b);
  });

  it("reuses the key when the same press is retried after a failure", async () => {
    let fail = true;
    const { request } = view(async (method) => {
      if (method === "post") {
        if (fail) {
          fail = false;
          throw new TypeError("Failed to fetch");
        }
        return { requestId: "x" };
      }
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() => expect(regenerateCalls(request)).toHaveLength(2));
    const [a, b] = regenerateCalls(request).map((c) => c[3]?.["Idempotency-Key"]);
    expect(b).toBe(a);
  });

  it("uses a new key when the student presses Regenerate again instead of Try again", async () => {
    let fail = true;
    const { request } = view(async (method) => {
      if (method === "post") {
        if (fail) {
          fail = false;
          throw new TypeError("Failed to fetch");
        }
        return { requestId: "x" };
      }
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    await screen.findByRole("button", { name: "Try again" });
    fireEvent.click(screen.getByRole("button", { name: "Regenerate resume" }));
    await waitFor(() => expect(regenerateCalls(request)).toHaveLength(2));
    const [a, b] = regenerateCalls(request).map((c) => c[3]?.["Idempotency-Key"]);
    expect(b).not.toBe(a);
  });

  it("says one is already running on 409 regeneration_in_progress", async () => {
    view(async (method) => {
      if (method === "post") throw new ApiError(409, "regeneration_in_progress", "x");
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    expect((await screen.findByText(/already being made/)).textContent).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("says to try again shortly on 409 render_in_progress", async () => {
    view(async (method) => {
      if (method === "post") throw new ApiError(409, "render_in_progress", "x");
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    expect((await screen.findByText(/still being made\. Try again shortly/)).textContent).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
  it("on 409 idempotency_key_reused, doesn't say this match is regenerating", async () => {
    view(async (method) => {
      if (method === "post") throw new ApiError(409, "idempotency_key_reused", "x");
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    expect(await screen.findByText(/didn't start a new resume for this job/)).toBeTruthy();
    expect(screen.queryByText(/already being made/)).toBeNull();
    expect(screen.queryByText(/Regenerating…/)).toBeNull();
    expect((screen.getByRole("button", { name: "Regenerate resume" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("criterion 8: Regenerating… and a disabled button while regenerating", () => {
  it("shows Regenerating… next to the current resume and disables Regenerate", async () => {
    view(async () => match({ regenerating: true }));
    await screen.findByRole("link", { name: "Open resume (PDF)" });
    expect(screen.getByText(/Regenerating…/).closest("p")?.textContent).toContain("Open resume (PDF)");
    expect((screen.getByRole("button", { name: "Regenerate resume" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("checks again while regenerating and re-enables the button when it's done", async () => {
    let calls = 0;
    view(async () => {
      calls += 1;
      return calls < 3
        ? match({ regenerating: true })
        : match({ regenerating: false, resume: { generation: 3, url: "https://cdn.test/g3.pdf", expiresAt: LATER } });
    });
    await screen.findByText(/Regenerating…/);
    await waitFor(() => expect(screen.queryByText(/Regenerating…/)).toBeNull());
    expect((screen.getByRole("button", { name: "Regenerate resume" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByRole("link", { name: "Open resume (PDF)" }).getAttribute("href")).toBe("https://cdn.test/g3.pdf");
  });

  it("takes down the 'making a new resume' message once the regeneration is done", async () => {
    let running = false;
    view(async (method) => {
      if (method === "post") {
        running = true;
        return { requestId: "k" };
      }
      return match({ regenerating: running });
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    expect(await screen.findByText(/making a new resume for this job/)).toBeTruthy();
    expect(screen.getByText(/Regenerating…/)).toBeTruthy();
    running = false; // the next poll finds it done
    await waitFor(() => expect(screen.queryByText(/Regenerating…/)).toBeNull());
    expect(screen.queryByText(/making a new resume for this job/)).toBeNull();
  });

  it("keeps the 'still being made' message, which isn't about a regeneration", async () => {
    view(async (method) => {
      if (method === "post") throw new ApiError(409, "render_in_progress", "x");
      return match();
    });
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    expect(await screen.findByText(/still being made\. Try again shortly/)).toBeTruthy();
    await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.getByText(/still being made\. Try again shortly/)).toBeTruthy();
  });
});


function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

describe("one posting key at a time", () => {
  const matchB = () =>
    match({ postingKey: "jobicy.2", regenerating: false, posting: { ...match().posting, title: "Data Engineer", applyUrl: "https://jobicy.com/jobs/2" } });

  it("going straight from A to B never shows A while acting on B, even with a slow B and a late poll from A", async () => {
    const lateA = deferred<unknown>();
    const slowB = deferred<unknown>();
    let aCalls = 0;
    const { api, request } = fakeApi(async (method, path) => {
      if (method === "get" && path === "/matches/jobicy.1") {
        aCalls += 1;
        return aCalls === 1 ? match({ regenerating: true }) : lateA.promise;
      }
      if (method === "get" && path === "/matches/jobicy.2") return slowB.promise;
      if (method === "put") return { appliedAt: "2026-12-04T09:00:00Z" };
      throw new Error(`unexpected ${method} ${path}`);
    });
    // No React key here, so this checks the screen's own guard, not only App's key.
    const props = { api, open: vi.fn(), now: () => NOW, pollMs: 5 };
    const { rerender } = render(<Match {...props} postingKey="jobicy.1" />);
    await screen.findByRole("heading", { name: "Backend Engineer" });
    await waitFor(() => expect(aCalls).toBeGreaterThan(1)); // A's poll is in flight

    rerender(<Match {...props} postingKey="jobicy.2" />);
    expect(screen.queryByRole("heading", { name: "Backend Engineer" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark as applied" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Regenerate resume" })).toBeNull();

    await act(async () => lateA.resolve(match({ regenerating: true })));
    expect(screen.queryByRole("heading", { name: "Backend Engineer" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Mark as applied" })).toBeNull();

    await act(async () => slowB.resolve(matchB()));
    expect(await screen.findByRole("heading", { name: "Data Engineer" })).toBeTruthy();
    expect(screen.queryByText(/Regenerating…/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Mark as applied" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("put", "/matches/jobicy.2/applied"));
    expect(request).not.toHaveBeenCalledWith("put", "/matches/jobicy.1/applied");
  });

  it("drops A's answer to a press that lands after moving to B", async () => {
    const answerA = deferred<unknown>();
    const { api } = fakeApi(async (method, path) => {
      if (method === "get" && path === "/matches/jobicy.1") return match();
      if (method === "get" && path === "/matches/jobicy.2") return matchB();
      if (method === "post" && path === "/matches/jobicy.1/regenerate") return answerA.promise;
      throw new Error(`unexpected ${method} ${path}`);
    });
    const props = { api, open: vi.fn(), now: () => NOW, pollMs: 5 };
    const { rerender } = render(<Match {...props} postingKey="jobicy.1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Regenerate resume" }));
    rerender(<Match {...props} postingKey="jobicy.2" />);
    await screen.findByRole("heading", { name: "Data Engineer" });
    await act(async () => answerA.resolve({ requestId: "k" }));
    expect(screen.queryByText(/Regenerating…/)).toBeNull();
    expect(screen.queryByText(/making a new resume/)).toBeNull();
  });

  it("drops A's applied answer that lands after moving to B", async () => {
    const answerA = deferred<unknown>();
    const { api } = fakeApi(async (method, path) => {
      if (method === "get" && path === "/matches/jobicy.1") return match();
      if (method === "get" && path === "/matches/jobicy.2") return matchB();
      if (method === "put" && path === "/matches/jobicy.1/applied") return answerA.promise;
      throw new Error(`unexpected ${method} ${path}`);
    });
    const props = { api, open: vi.fn(), now: () => NOW, pollMs: 5 };
    const { rerender } = render(<Match {...props} postingKey="jobicy.1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Mark as applied" }));
    rerender(<Match {...props} postingKey="jobicy.2" />);
    await screen.findByRole("heading", { name: "Data Engineer" });
    await act(async () => answerA.resolve({ appliedAt: "2026-12-04T09:00:00Z" }));
    expect(screen.queryByRole("button", { name: "Unmark" })).toBeNull();
    expect(screen.getByRole("button", { name: "Mark as applied" })).toBeTruthy();
  });
});
