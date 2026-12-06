// WEB-T12 criteria 1 to 6, at the level of the rendered screen. The bank is the bank package's
// own contract example (EB-I03), so a change to that shape fails here.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api } from "../api";
import { ApiError } from "../api";
import type { Bank } from "./bank";
import { Resume, type SendFile } from "./Resume";

const here = dirname(fileURLToPath(import.meta.url));
const CONTRACT = resolve(here, "../../../libs/experience_bank/contracts/get_bank.example.json");
const bank = (): Bank => JSON.parse(readFileSync(CONTRACT, "utf8")) as Bank;

const LINK = {
  docId: "doc2",
  upload: { url: "https://uploads.example.test/", fields: { key: "uploads/sub/doc2.tex", "Content-Type": "application/x-tex", policy: "p" } },
  expiresAt: "2026-12-06T20:00:00Z",
};

/** A fake API. GET /experience answers from `states` in turn (the last repeats). */
function fakeApi(states: unknown[], handlers: { upload?: () => Promise<unknown>; remove?: () => Promise<unknown> } = {}) {
  let n = 0;
  const request = vi.fn(async (method: string, path: string, _body?: unknown) => {
    if (method === "get" && path === "/experience") {
      const state = states[Math.min(n, states.length - 1)];
      n += 1;
      if (state instanceof Error) throw state;
      return state;
    }
    if (method === "post" && path === "/uploads") return handlers.upload ? handlers.upload() : LINK;
    if (method === "delete" && path === "/experience") return handlers.remove ? handlers.remove() : null;
    throw new Error(`unexpected ${method} ${path}`);
  });
  return { api: { request, getMe: vi.fn() } as unknown as Api, request };
}

const ok: SendFile = async () => new Response(null, { status: 204 });
const tex = (name = "resume.tex", body = "\\documentclass{article}") => new File([body], name, { type: "application/x-tex" });

function choose(file: File) {
  fireEvent.change(screen.getByLabelText("Resume file"), { target: { files: [file] } });
}

async function ready() {
  return screen.findByRole("form", { name: "Upload a resume" });
}

afterEach(cleanup);

describe("criterion 1: one .tex file, other extensions refused before any request", () => {
  it("refuses a file with another extension and sends nothing", async () => {
    const send = vi.fn(ok);
    const { api, request } = fakeApi([{ status: "none" }]);
    render(<Resume api={api} sendFile={send} pollMs={1} />);
    await ready();
    choose(new File(["x"], "resume.pdf", { type: "application/pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect((await screen.findByRole("alert")).textContent).toContain(".tex");
    expect(request).toHaveBeenCalledTimes(1); // only the first GET /experience
    expect(send).not.toHaveBeenCalled();
  });

  it("offers only .tex files in the picker, and accepts an upper-case extension", async () => {
    const { api, request } = fakeApi([{ status: "none" }, { status: "parsed", docId: "doc2", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    await ready();
    expect(screen.getByLabelText("Resume file").getAttribute("accept")).toBe(".tex");
    choose(tex("RESUME.TEX"));
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("post", "/uploads", { regenerate: false }));
  });
});

describe("criterion 2: keep (the default) or regenerate, sent with POST /uploads", () => {
  it("selects keep my existing resumes by default and sends regenerate: false", async () => {
    const { api, request } = fakeApi([{ status: "none" }, { status: "parsed", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    await ready();
    expect((screen.getByLabelText(/Keep my existing resumes/) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText(/Regenerate resumes/) as HTMLInputElement).checked).toBe(false);
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("post", "/uploads", { regenerate: false }));
  });

  it("sends regenerate: true when the student chooses it", async () => {
    const { api, request } = fakeApi([{ status: "none" }, { status: "parsed", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    await ready();
    fireEvent.click(screen.getByLabelText(/Regenerate resumes/));
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await waitFor(() => expect(request).toHaveBeenCalledWith("post", "/uploads", { regenerate: true }));
  });

  it("says to try again when POST /uploads fails, and sends no file", async () => {
    const send = vi.fn(ok);
    const { api } = fakeApi([{ status: "none" }], {
      upload: async () => {
        throw new ApiError(500, "internal_error", "Something went wrong.");
      },
    });
    render(<Resume api={api} sendFile={send} pollMs={1} />);
    await ready();
    fireEvent.click(screen.getByLabelText(/Regenerate resumes/));
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't upload the file");
    expect(send).not.toHaveBeenCalled();
  });
});

describe("criterion 3: send to the link, then check until parsed or failed", () => {
  it("sends the returned fields and the file to the returned url, then polls until settled", async () => {
    const send = vi.fn(ok);
    const { api, request } = fakeApi([
      { status: "none" },
      { status: "awaiting_file", docId: "doc2" },
      { status: "pending", docId: "doc2" },
      { status: "parsed", docId: "doc2", bank: bank() },
    ]);
    render(<Resume api={api} sendFile={send} pollMs={1} />);
    await ready();
    const file = tex();
    choose(file);
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByRole("heading", { name: "Your experience bank" })).toBeTruthy();
    expect(send).toHaveBeenCalledTimes(1);
    const [url, form] = send.mock.calls[0];
    expect(url).toBe(LINK.upload.url);
    const sent = [...form.entries()];
    expect(sent.slice(0, 3)).toEqual(Object.entries(LINK.upload.fields));
    expect(sent[3][0]).toBe("file"); // S3 needs the file after every field
    expect((sent[3][1] as File).name).toBe(file.name);
    expect(request.mock.calls.filter(([m, p]) => m === "get" && p === "/experience")).toHaveLength(4);
  });

  it("shows the failure reason, and keeps the earlier bank", async () => {
    const { api } = fakeApi([{ status: "none" }, { status: "failed", docId: "doc2", reason: "dangerous_command", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    await ready();
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("LaTeX command Froop doesn't allow");
    expect(alert.textContent).toContain("earlier resume is still in use");
    expect(screen.getByRole("heading", { name: "Your experience bank" })).toBeTruthy();
  });

  it("shows an unknown failure reason as is", async () => {
    render(<Resume api={fakeApi([{ status: "failed", reason: "something_new" }]).api} sendFile={ok} pollMs={1} />);
    expect((await screen.findByRole("alert")).textContent).toContain("something_new");
  });

  it("reports a file S3 refuses at once, without polling", async () => {
    const tooBig: SendFile = async () =>
      new Response("<Error><Code>EntityTooLarge</Code></Error>", { status: 400 });
    const { api, request } = fakeApi([{ status: "none" }]);
    render(<Resume api={api} sendFile={tooBig} pollMs={1} />);
    await ready();
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect((await screen.findByRole("alert")).textContent).toContain("over 1 MB");
    expect(request.mock.calls.filter(([m]) => m === "get")).toHaveLength(1);
  });

  it("after the file is sent, a failed status read never asks to upload again, and checking again resends nothing", async () => {
    const send = vi.fn(ok);
    const { api, request } = fakeApi([
      { status: "none" },
      new ApiError(503, "internal_error", "Down."),
      { status: "parsed", docId: "doc2", bank: bank() },
    ]);
    render(<Resume api={api} sendFile={send} pollMs={1} />);
    await ready();
    fireEvent.click(screen.getByLabelText(/Regenerate resumes/));
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("don't need to upload it again");
    expect(alert.textContent).not.toContain("couldn't upload");
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(await screen.findByRole("heading", { name: "Your experience bank" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(send).toHaveBeenCalledTimes(1);
    expect(request.mock.calls.filter(([m, p]) => m === "post" && p === "/uploads")).toHaveLength(1);
  });

  it("says a chosen regeneration runs once the file is read, until it has been read", async () => {
    const reading = { status: "pending", docId: "doc2" };
    const { api } = fakeApi([{ status: "none" }, reading, reading, reading, { status: "parsed", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={5} />);
    await ready();
    fireEvent.click(screen.getByLabelText(/Regenerate resumes/));
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    expect(await screen.findByText(/regenerate the resumes for your existing matches once it has read this file/)).toBeTruthy();
    await screen.findByRole("heading", { name: "Your experience bank" });
    await waitFor(() => expect(screen.queryByText(/once it has read this file/)).toBeNull());
  });

  it("empties the file box after an upload, so it never shows a file the screen no longer holds", async () => {
    const { api } = fakeApi([{ status: "none" }, { status: "parsed", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    await ready();
    const before = screen.getByLabelText("Resume file");
    choose(tex());
    fireEvent.click(screen.getByRole("button", { name: "Upload" }));
    await screen.findByRole("heading", { name: "Your experience bank" });
    const after = screen.getByLabelText("Resume file") as HTMLInputElement;
    expect(after).not.toBe(before); // a fresh, empty box
    expect(after.files?.length ?? 0).toBe(0);
  });

  it("keeps checking on load while an earlier upload is still being read", async () => {
    const { api } = fakeApi([{ status: "pending" }, { status: "parsed", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    expect(await screen.findByRole("heading", { name: "Your experience bank" })).toBeTruthy();
  });
});

describe("criterion 4: the bank, grouped by section, with each item's text as returned", () => {
  it("shows every section under its heading, using text and never source", async () => {
    const data = bank();
    render(<Resume api={fakeApi([{ status: "parsed", docId: "doc1", bank: data }]).api} sendFile={ok} pollMs={1} />);
    const shown = await screen.findByLabelText("Experience bank");
    for (const heading of ["Education", "Experience", "Projects", "Technical Skills"]) {
      expect(within(shown).getByRole("heading", { name: heading })).toBeTruthy();
    }
    const experience = within(shown).getByRole("region", { name: "Experience" });
    expect(within(experience).getByText("Cut report time by 40% with Python")).toBeTruthy();
    expect(within(experience).getByText("Mentored two new interns")).toBeTruthy();
    expect(within(shown).getByText("Gradebook | Flask · 2024")).toBeTruthy();
    expect(within(shown).getByText("Python, C/C++")).toBeTruthy();
    expect(within(shown).getByText(data.header!.text)).toBeTruthy();
    expect(shown.textContent).not.toContain("\\textbf");
  });
});

describe("criterion 5: unclassified sections are shown and explained", () => {
  it("marks them not yet classified and says uploading again tries again", async () => {
    render(
      <Resume
        api={fakeApi([{ status: "parsed_with_unclassified", reason: "classification_deferred", bank: bank() }]).api}
        sendFile={ok}
        pollMs={1}
      />,
    );
    const item = await screen.findByRole("article", { name: "Hackathons (not yet classified)" });
    expect(within(item).getByText("Placed 2nd at Example Hacks")).toBeTruthy();
    const text = screen.getByLabelText("Experience bank").textContent ?? "";
    expect(text).toContain("Nothing retries them automatically");
    expect(text).toContain("upload the file again to try again");
    expect(text).toContain("sorting budget");
  });
});

describe("criterion 6: deleting asks first, then shows no bank", () => {
  it("asks for confirmation, sends nothing on cancel, and deletes on confirm", async () => {
    const { api, request } = fakeApi([{ status: "parsed", bank: bank() }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete my experience bank" }));
    expect(screen.getByRole("group", { name: "Confirm deletion" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(request.mock.calls.some(([m]) => m === "delete")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Delete my experience bank" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete it" }));
    expect(await screen.findByText("You haven't uploaded a resume yet.")).toBeTruthy();
    expect(request).toHaveBeenCalledWith("delete", "/experience");
    expect(screen.queryByLabelText("Experience bank")).toBeNull();
  });

  it("keeps the bank and shows an error when the delete fails", async () => {
    const { api } = fakeApi([{ status: "parsed", bank: bank() }], {
      remove: async () => {
        throw new ApiError(500, "internal_error", "Something went wrong.");
      },
    });
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    fireEvent.click(await screen.findByRole("button", { name: "Delete my experience bank" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete it" }));
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't delete");
    expect(screen.getByLabelText("Experience bank")).toBeTruthy();
  });
});

describe("loading", () => {
  it("shows an error and a way to try again when GET /experience fails", async () => {
    const { api } = fakeApi([new ApiError(500, "internal_error", "x"), { status: "none" }]);
    render(<Resume api={api} sendFile={ok} pollMs={1} />);
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't load");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("You haven't uploaded a resume yet.")).toBeTruthy();
  });
});
