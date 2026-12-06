// WEB-T15: one describe block per acceptance criterion.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Api } from "../api";
import { ApiError } from "../api";
import { MAX_TERM_LENGTH, MAX_TERMS, Settings, termProblem, type SettingsValues } from "./Settings";

const STORED: SettingsValues = {
  deliveryMode: "daily",
  titleIncludes: ["intern", "junior"],
  titleExcludes: ["senior"],
  locationIncludes: ["Remote"],
};

function me(settings: SettingsValues) {
  return { profile: { email: "student@example.edu" }, settings };
}

/** A fake API: GET /me answers `stored`; PUT /me echoes the body unless `put` says otherwise. */
function fakeApi(stored: SettingsValues = STORED, put?: (body: unknown) => Promise<unknown>) {
  const request = vi.fn(async (method: string, _path: string, body?: unknown) => {
    if (method === "get") return me(stored);
    return put ? put(body) : me(body as SettingsValues);
  });
  return { api: { request, getMe: vi.fn() } as unknown as Api, request };
}

async function renderScreen(api: Api) {
  render(<Settings api={api} />);
  await screen.findByRole("button", { name: "Save settings" });
}

function group(label: string) {
  return screen.getByRole("group", { name: label });
}

function addTerm(label: string, term: string) {
  const input = screen.getByLabelText(`New term for ${label}`);
  fireEvent.change(input, { target: { value: term } });
  fireEvent.click(within(group(`Add to ${label}`)).getByRole("button", { name: "Add" }));
}

function putCalls(request: ReturnType<typeof fakeApi>["request"]) {
  return request.mock.calls.filter(([method]) => method === "put");
}

afterEach(cleanup);

describe("criterion 1: the screen shows the stored settings", () => {
  it("loads them with GET /me", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    expect(request).toHaveBeenCalledWith("get", "/me");
  });

  it("shows the delivery mode and the three lists", async () => {
    const { api } = fakeApi({ ...STORED, deliveryMode: "hourly" });
    await renderScreen(api);
    expect((screen.getByRole("radio", { name: /Hourly digest/ }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole("radio", { name: /Daily digest/ }) as HTMLInputElement).checked).toBe(false);
    const titleIncludes = screen.getByRole("list", { name: "Title includes terms" });
    expect(within(titleIncludes).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "intern Remove",
      "junior Remove",
    ]);
    expect(screen.getByRole("list", { name: "Title excludes terms" }).textContent).toContain("senior");
    expect(screen.getByRole("list", { name: "Location includes terms" }).textContent).toContain("Remote");
  });

  it("shows an error, with a way to try again, when the settings can't be loaded", async () => {
    let fail = true;
    const request = vi.fn(async () => {
      if (fail) throw new ApiError(500, "internal_error", "Something went wrong.");
      return me(STORED);
    });
    render(<Settings api={{ request, getMe: vi.fn() } as unknown as Api} />);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save settings" })).toBeNull();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: "Save settings" })).toBeTruthy();
  });
});

describe("criterion 2: changing the mode and the terms", () => {
  it("changes the delivery mode", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    fireEvent.click(screen.getByRole("radio", { name: /Instant/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(putCalls(request)).toHaveLength(1));
    expect((putCalls(request)[0][2] as SettingsValues).deliveryMode).toBe("instant");
  });

  it("adds a term to each list, trimmed, and shows it", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    addTerm("Title includes", "  new grad ");
    addTerm("Title excludes", "staff");
    addTerm("Location includes", "New York");
    expect(screen.getByRole("list", { name: "Title includes terms" }).textContent).toContain("new grad");
    expect((screen.getByLabelText("New term for Title includes") as HTMLInputElement).value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(putCalls(request)).toHaveLength(1));
    expect(putCalls(request)[0][2]).toEqual({
      deliveryMode: "daily",
      titleIncludes: ["intern", "junior", "new grad"],
      titleExcludes: ["senior", "staff"],
      locationIncludes: ["Remote", "New York"],
    });
  });

  it("removes a term", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    fireEvent.click(screen.getByRole("button", { name: "Remove intern from Title includes" }));
    expect(screen.getByRole("list", { name: "Title includes terms" }).textContent).not.toContain("intern");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(putCalls(request)).toHaveLength(1));
    expect((putCalls(request)[0][2] as SettingsValues).titleIncludes).toEqual(["junior"]);
  });

  it("refuses a repeated term (ignoring case) and an empty one", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    addTerm("Title includes", "INTERN");
    expect((await screen.findByRole("alert")).textContent).toContain("already");
    addTerm("Title includes", "   ");
    expect(screen.getByRole("alert").textContent).toContain("Enter a term");
    expect(putCalls(request)).toHaveLength(0);
  });
});

describe("criterion 3: the limits, before any request", () => {
  it("stops a list at 20 terms", async () => {
    const full = Array.from({ length: MAX_TERMS - 1 }, (_, i) => `term ${i}`);
    const { api, request } = fakeApi({ ...STORED, titleExcludes: full });
    await renderScreen(api);
    addTerm("Title excludes", "the twentieth");
    expect(screen.getByRole("list", { name: "Title excludes terms" }).querySelectorAll("li")).toHaveLength(MAX_TERMS);
    // The twenty-first can't be added: the controls are off.
    expect((screen.getByLabelText("New term for Title excludes") as HTMLInputElement).disabled).toBe(true);
    expect(within(group("Add to Title excludes")).getByRole("button", { name: "Add" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("list", { name: "Title excludes terms" }).querySelectorAll("li")).toHaveLength(MAX_TERMS);
    expect(putCalls(request)).toHaveLength(0);
  });

  it("refuses a 21st term even when the add is forced", () => {
    const twenty = Array.from({ length: MAX_TERMS }, (_, i) => `term ${i}`);
    expect(termProblem(twenty, "one more")).toContain("at most 20");
  });

  it("stops a term at 60 characters", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    expect((screen.getByLabelText("New term for Title includes") as HTMLInputElement).maxLength).toBe(MAX_TERM_LENGTH);
    // A value past the limit that gets in anyway (such as a paste in a browser that ignores maxLength).
    addTerm("Title includes", "x".repeat(MAX_TERM_LENGTH + 1));
    expect((await screen.findByRole("alert")).textContent).toContain("at most 60");
    expect(screen.getByRole("list", { name: "Title includes terms" }).querySelectorAll("li")).toHaveLength(2);
    addTerm("Title includes", "y".repeat(MAX_TERM_LENGTH));
    expect(screen.getByRole("list", { name: "Title includes terms" }).querySelectorAll("li")).toHaveLength(3);
    expect(putCalls(request)).toHaveLength(0);
  });
});

describe("criterion 4: saving", () => {
  it("sends the whole settings object with PUT /me and shows what the API returns", async () => {
    const { api, request } = fakeApi();
    await renderScreen(api);
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(putCalls(request)).toHaveLength(1));
    expect(putCalls(request)[0]).toEqual(["put", "/me", STORED]);
    expect(await screen.findByText("Settings saved.")).toBeTruthy();
  });

  it("disables the editable controls while saving, so a late response can't overwrite an edit", async () => {
    let finish!: (value: unknown) => void;
    const { api, request } = fakeApi(STORED, (body) => new Promise((resolve) => (finish = () => resolve(me(body as SettingsValues)))));
    await renderScreen(api);
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(putCalls(request)).toHaveLength(1));

    // Mid-save: every editable control is disabled, and an attempted edit changes nothing.
    for (const radio of screen.getAllByRole("radio")) expect((radio as HTMLInputElement).disabled).toBe(true);
    for (const label of ["Title includes", "Title excludes", "Location includes"]) {
      expect((screen.getByLabelText(`New term for ${label}`) as HTMLInputElement).disabled).toBe(true);
      expect((within(group(`Add to ${label}`)).getByRole("button", { name: "Add" }) as HTMLButtonElement).disabled).toBe(true);
    }
    for (const remove of screen.getAllByRole("button", { name: /^Remove / })) expect((remove as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("New term for Title excludes"), { target: { value: "staff" } });
    fireEvent.keyDown(screen.getByLabelText("New term for Title excludes"), { key: "Enter" });
    fireEvent.click(screen.getByRole("radio", { name: /Instant/ }));

    finish(undefined);
    expect(await screen.findByText("Settings saved.")).toBeTruthy();
    // What is shown is what was saved, and the controls work again.
    expect((screen.getByRole("radio", { name: /Daily digest/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByRole("list", { name: "Title excludes terms" }).textContent).not.toContain("staff");
    expect((screen.getByRole("radio", { name: /Instant/ }) as HTMLInputElement).disabled).toBe(false);
  });

  it("shows a 400 as a message and keeps what the student entered", async () => {
    const { api } = fakeApi(
      STORED,
      async () => {
        throw new ApiError(400, "invalid_settings", "titleIncludes repeats a term.");
      },
    );
    await renderScreen(api);
    fireEvent.click(screen.getByRole("radio", { name: /Instant/ }));
    addTerm("Title excludes", "staff");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect((await screen.findByRole("alert")).textContent).toBe("titleIncludes repeats a term.");
    expect((screen.getByRole("radio", { name: /Instant/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByRole("list", { name: "Title excludes terms" }).textContent).toContain("staff");
    expect(screen.queryByText("Settings saved.")).toBeNull();
  });

  it("shows a general message, and keeps the form, when saving fails for another reason", async () => {
    const { api } = fakeApi(STORED, async () => {
      throw new ApiError(500, "internal_error", "Something went wrong.");
    });
    await renderScreen(api);
    addTerm("Title excludes", "staff");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect((await screen.findByRole("alert")).textContent).toContain("couldn't be saved");
    expect(screen.getByRole("list", { name: "Title excludes terms" }).textContent).toContain("staff");
  });
});

describe("criterion 5: an empty title list matches everything", () => {
  it("says so, with a list that has terms or none", async () => {
    const { api } = fakeApi({ ...STORED, titleIncludes: [] });
    await renderScreen(api);
    expect(screen.getByText(/empty list matches every posting/i)).toBeTruthy();
    cleanup();
    const second = fakeApi();
    await renderScreen(second.api);
    expect(screen.getByText(/empty list matches every posting/i)).toBeTruthy();
  });
});
