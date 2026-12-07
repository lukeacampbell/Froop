// WEB-T12: the Resume screen (WEB-009). The student uploads one .tex file through the link
// POST /uploads returns, Froop parses it, and the screen shows the experience bank from
// GET /experience. Deleting the bank uses DELETE /experience.
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import type { Api } from "../api";
import { ApiError } from "../api";
import type { components } from "../api-types.gen";
import { FIELD_ORDER, type Bank, type Entry, type Section } from "./bank";

type Experience = components["schemas"]["ExperienceOut"];
type UploadOut = components["schemas"]["UploadOut"];

/** Sends the file to S3. A prop so tests don't reach the network. */
export type SendFile = (url: string, form: FormData) => Promise<Response>;

const IN_PROGRESS = ["awaiting_file", "pending"];

/** Why an upload failed (EB-019, EB-021, the parser's reasons), in words. Unknown codes show as is. */
const FAILURE: Record<string, string> = {
  too_large: "The file is over 1 MB.",
  not_utf8: "The file isn't plain UTF-8 text.",
  dangerous_command: "The file uses a LaTeX command Froop doesn't allow.",
  timeout: "Reading the file took too long.",
};

/** Why sections stayed unclassified (EB-027). */
const UNCLASSIFIED: Record<string, string> = {
  classification_deferred: "Froop has used its sorting budget for now.",
  blocked_configuration: "Sorting isn't set up right now.",
  not_classified: "Froop couldn't work out where these belong.",
};

function readExperience(payload: unknown): Experience {
  const value = payload as Partial<Experience> | null;
  if (!value || typeof value.status !== "string") throw new Error("Unexpected response");
  return value as Experience;
}

function EntryView({ entry }: { entry: Entry }) {
  const fields = FIELD_ORDER.filter((name) => entry.fields[name]).map((name) => entry.fields[name].text);
  return (
    <li>
      <span>{fields.join(" · ")}</span>
      {entry.bullets.length > 0 && (
        <ul>
          {entry.bullets.map((b) => (
            <li key={b.itemId}>{b.text}</li>
          ))}
        </ul>
      )}
      {entry.subEntries.length > 0 && (
        <ul>
          {entry.subEntries.map((sub) => (
            <EntryView key={sub.itemId} entry={sub} />
          ))}
        </ul>
      )}
    </li>
  );
}

function SectionView({ section }: { section: Section }) {
  return (
    <section aria-labelledby={`section-${section.itemId}`}>
      <h3 id={`section-${section.itemId}`}>{section.heading.text}</h3>
      {section.entries.length > 0 && (
        <ul>
          {section.entries.map((e) => (
            <EntryView key={e.itemId} entry={e} />
          ))}
        </ul>
      )}
      {section.bullets.length > 0 && (
        <ul>
          {section.bullets.map((b) => (
            <li key={b.itemId}>{b.text}</li>
          ))}
        </ul>
      )}
      {section.skillCategories.map((c) => (
        <p key={c.itemId}>
          <strong>{c.name.text}:</strong> {c.skills.map((s) => s.text).join(", ")}
        </p>
      ))}
    </section>
  );
}

/** Criteria 4 and 5: the bank grouped by section, every item's `text` exactly as returned. */
function BankView({ bank, reason }: { bank: Bank; reason: string | null | undefined }) {
  return (
    <div aria-label="Experience bank">
      {bank.header && <p>{bank.header.text}</p>}
      {Object.entries(bank.sections).map(([category, sections]) => (
        <div key={category} data-category={category}>
          {sections.map((s) => (
            <SectionView key={s.itemId} section={s} />
          ))}
        </div>
      ))}
      {bank.unclassified.length > 0 && (
        <section aria-labelledby="unclassified-heading">
          <h3 id="unclassified-heading">Not yet classified</h3>
          <p>
            {reason && UNCLASSIFIED[reason] ? `${UNCLASSIFIED[reason]} ` : ""}
            Froop couldn't sort these sections, so it won't use them for matching. Nothing retries them automatically:
            upload the file again to try again.
          </p>
          {bank.unclassified.map((u) => (
            <article key={u.itemId} aria-label={`${u.heading.text} (not yet classified)`}>
              <h4>
                {u.heading.text} <em>(not yet classified)</em>
              </h4>
              <p>{u.text}</p>
            </article>
          ))}
        </section>
      )}
    </div>
  );
}

function StatusLine({ experience }: { experience: Experience }) {
  switch (experience.status) {
    case "none":
      return <p>You haven't uploaded a resume yet.</p>;
    case "awaiting_file":
    case "pending":
      return <p role="status">Reading your resume…</p>;
    case "failed": {
      const reason = experience.reason ?? "";
      return (
        <p role="alert">
          Froop couldn't read your last upload. {FAILURE[reason] ?? (reason ? `(${reason})` : "")}
          {experience.bank ? " Your earlier resume is still in use." : ""}
        </p>
      );
    }
    case "expired":
      return (
        <p role="alert">
          The upload link expired before a file arrived. Upload again.
          {experience.bank ? " Your earlier resume is still in use." : ""}
        </p>
      );
    default:
      return null;
  }
}

export function Resume({ api, sendFile, pollMs = 2000 }: { api: Api; sendFile?: SendFile; pollMs?: number }) {
  const [experience, setExperience] = useState<Experience | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [file, setFile] = useState<File | null>(null);
  const [regenerate, setRegenerate] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [statusReadFailed, setStatusReadFailed] = useState(false);
  const [regenerationQueued, setRegenerationQueued] = useState(false);
  /** Changes after each upload, so the browser's file box empties along with `file`. */
  const [fileBox, setFileBox] = useState(0);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const alive = useRef(true);
  const send: SendFile = sendFile ?? ((url, form) => fetch(url, { method: "POST", body: form }));

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = useCallback(async () => readExperience(await api.request("get", "/experience")), [api]);

  // Criterion 3: check GET /experience until the status is no longer awaiting_file or pending.
  const pollUntilSettled = useCallback(async () => {
    for (;;) {
      const latest = await load();
      if (!alive.current) return;
      setExperience(latest);
      if (!IN_PROGRESS.includes(latest.status)) return;
      await new Promise((resolve) => setTimeout(resolve, pollMs));
      if (!alive.current) return;
    }
  }, [load, pollMs]);

  useEffect(() => {
    setLoadFailed(false);
    pollUntilSettled().catch((error: unknown) => {
      if (alive.current && !(error instanceof ApiError && error.status === 401)) setLoadFailed(true);
    });
  }, [pollUntilSettled, attempt]);

  async function upload(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    // Criterion 1: only a .tex file, checked before any request is made.
    if (!file) {
      setProblem("Choose a .tex file to upload.");
      return;
    }
    if (!file.name.toLowerCase().endsWith(".tex")) {
      setProblem("Froop reads LaTeX resumes only. Choose a .tex file.");
      return;
    }
    setUploading(true);
    setStatusReadFailed(false);
    setRegenerationQueued(false);
    try {
      // Criterion 2: the keep-or-regenerate choice goes with POST /uploads.
      const link = (await api.request("post", "/uploads", { regenerate })) as UploadOut;
      const form = new FormData();
      for (const [name, value] of Object.entries(link.upload.fields)) form.append(name, value);
      form.append("file", file);
      const sent = await send(link.upload.url, form);
      if (!sent.ok) {
        // Criterion 3: a file S3 refuses is reported at once.
        const body = await sent.text().catch(() => "");
        setProblem(
          body.includes("EntityTooLarge")
            ? "The file is over 1 MB, so it wasn't uploaded."
            : "The file was refused, so it wasn't uploaded. Try again.",
        );
        return;
      }
      setFile(null);
      setFileBox((n) => n + 1);
      setRegenerationQueued(regenerate);
      // The file is with Froop now. A failed status read must not ask the student to upload
      // again: with regenerate chosen, a second upload would start a second regeneration.
      await checkStatus();
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return;
      // Nothing was sent to S3: POST /uploads failed, so there's no link (WEB-013) and it's safe to try again.
      setProblem("Froop couldn't upload the file. Try again.");
    } finally {
      if (alive.current) setUploading(false);
    }
  }

  async function checkStatus() {
    setStatusReadFailed(false);
    try {
      await pollUntilSettled();
      // The file has been read (or refused), so "once it has read this file" no longer applies.
      if (alive.current) setRegenerationQueued(false);
    } catch (error) {
      if (alive.current && !(error instanceof ApiError && error.status === 401)) setStatusReadFailed(true);
    }
  }

  async function deleteBank() {
    setDeleting(true);
    setProblem(null);
    try {
      await api.request("delete", "/experience");
      // Criterion 6: afterwards the screen shows that there is no bank.
      setExperience({ status: "none", bank: null });
      setRegenerationQueued(false);
      setConfirmingDelete(false);
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) setProblem("Froop couldn't delete your experience bank. Try again.");
    } finally {
      setDeleting(false);
    }
  }

  const bank = (experience?.bank ?? null) as Bank | null;

  return (
    <section>
      <h1>Resume</h1>
      {loadFailed ? (
        <>
          <p role="alert">Froop couldn't load your resume.</p>
          <button type="button" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </>
      ) : experience === null ? (
        <p role="status">Loading…</p>
      ) : (
        <>
          <StatusLine experience={experience} />

          <form onSubmit={(event) => void upload(event)} aria-label="Upload a resume">
            <h2>Upload a resume</h2>
            <p>Upload your resume as one LaTeX (.tex) file of up to 1 MB, written with Jake's resume template.</p>
            <input
              key={fileBox}
              type="file"
              aria-label="Resume file"
              accept=".tex"
              disabled={uploading}
              onChange={(event) => {
                setFile(event.target.files?.[0] ?? null);
                setProblem(null);
              }}
            />
            <fieldset disabled={uploading}>
              <legend>Resumes for matches you already have</legend>
              <label>
                <input type="radio" name="regenerate" checked={!regenerate} onChange={() => setRegenerate(false)} /> Keep my
                existing resumes
              </label>
              <label>
                <input type="radio" name="regenerate" checked={regenerate} onChange={() => setRegenerate(true)} /> Regenerate
                resumes for my existing matches
              </label>
            </fieldset>
            <button type="submit" disabled={uploading || IN_PROGRESS.includes(experience.status)}>
              {uploading ? "Uploading…" : "Upload"}
            </button>
          </form>
          {problem && <p role="alert">{problem}</p>}
          {regenerationQueued && !problem && (
            <p>Froop will regenerate the resumes for your existing matches once it has read this file.</p>
          )}
          {statusReadFailed && (
            <>
              <p role="alert">
                Your file was uploaded, but Froop couldn't check how reading it is going. You don't need to upload it again.
              </p>
              <button type="button" onClick={() => void checkStatus()}>
                Check again
              </button>
            </>
          )}

          {bank && (
            <>
              <h2>Your experience bank</h2>
              <BankView bank={bank} reason={experience.status === "parsed_with_unclassified" ? experience.reason : null} />
              {confirmingDelete ? (
                <div role="group" aria-label="Confirm deletion">
                  <p>Delete your experience bank? Froop stops matching you until you upload again. This can't be undone.</p>
                  <button type="button" disabled={deleting} onClick={() => void deleteBank()}>
                    Delete it
                  </button>
                  <button type="button" disabled={deleting} onClick={() => setConfirmingDelete(false)}>
                    Cancel
                  </button>
                </div>
              ) : (
                <button type="button" onClick={() => setConfirmingDelete(true)}>
                  Delete my experience bank
                </button>
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}
