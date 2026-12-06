// WEB-T14 criteria 2 to 8: one match (WEB-009). The posting, how to apply, the resume made for
// it and the earlier ones, applied, and regeneration.
import { useCallback, useEffect, useRef, useState } from "react";
import type { Api } from "../api";
import { ApiError, pathWith } from "../api";
import type { components } from "../api-types.gen";
import { formatDate } from "./Matches";

type MatchData = components["schemas"]["MatchOut"];
type ResumeLink = components["schemas"]["ResumeLink"];
type Applied = components["schemas"]["AppliedOut"];

/** A link this close to its expiry is treated as expired, to allow for clock differences. */
const EXPIRY_MARGIN_MS = 30_000;

const DELIVERY: Record<string, string> = {
  pending: "Your resume for this job is being made.",
  skipped: "Froop skipped making a resume for this job.",
  failed: "Froop couldn't make a resume for this job.",
};

const EMAIL: Record<string, string> = {
  pending: "Email not sent yet",
  sending: "Email sending",
  sent: "Email sent",
  failed: "Email failed",
};

function readMatch(payload: unknown): MatchData {
  const value = payload as Partial<MatchData> | null;
  if (!value || typeof value.postingKey !== "string" || !value.posting) throw new Error("Unexpected response");
  return { ...value, earlierResumes: value.earlierResumes ?? [] } as MatchData;
}

function newKey(): string {
  return crypto.randomUUID();
}

export interface MatchProps {
  api: Api;
  postingKey: string;
  /** Opens a resume link. A prop so tests can see it. */
  open?: (url: string) => void;
  now?: () => number;
  /** How often to check the match while a regeneration runs. */
  pollMs?: number;
}

export function Match({ api, postingKey, open, now = Date.now, pollMs = 10_000 }: MatchProps) {
  const [data, setData] = useState<MatchData | null>(null);
  const [loadProblem, setLoadProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [applying, setApplying] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  /** The key of a Regenerate press that hasn't had an answer yet, reused if that press is retried. */
  const pressKey = useRef<string | null>(null);
  const path = pathWith("/matches/{postingKey}", { postingKey });
  const openUrl = open ?? ((url: string) => void window.open(url, "_blank", "noopener"));

  const fetchMatch = useCallback(async () => readMatch(await api.request("get", path)), [api, path]);

  useEffect(() => {
    let cancelled = false;
    setLoadProblem(null);
    fetchMatch()
      .then((m) => !cancelled && setData(m))
      .catch((error: unknown) => {
        if (cancelled || (error instanceof ApiError && error.status === 401)) return;
        setLoadProblem(error instanceof ApiError && error.status === 404 ? "This match doesn't exist." : "Froop couldn't load this match.");
      });
    return () => {
      cancelled = true;
    };
  }, [fetchMatch, attempt]);

  // Criterion 8: while a regeneration runs, check again until it's done.
  const regenerating = data?.regenerating === true;
  useEffect(() => {
    if (!regenerating) return;
    const timer = setInterval(() => {
      fetchMatch().then(setData, () => undefined);
    }, pollMs);
    return () => clearInterval(timer);
  }, [regenerating, fetchMatch, pollMs]);

  /** Criterion 5: an expired link is swapped for a fresh one from the API, never shown as an error. */
  async function openResume(event: React.MouseEvent, link: ResumeLink) {
    if (now() < Date.parse(link.expiresAt) - EXPIRY_MARGIN_MS) return; // the link still works
    event.preventDefault();
    try {
      const fresh = await fetchMatch();
      setData(fresh);
      const same = [fresh.resume, ...fresh.earlierResumes].find((r) => r?.generation === link.generation);
      if (same) openUrl(same.url);
      else setProblem("That resume is no longer available.");
    } catch {
      setProblem("Froop couldn't open the resume. Try again.");
    }
  }

  // Criterion 6: the screen shows what the API answered.
  async function setApplied(applied: boolean) {
    setApplying(true);
    setProblem(null);
    try {
      const appliedPath = pathWith("/matches/{postingKey}/applied", { postingKey });
      if (applied) {
        const answer = (await api.request("put", appliedPath)) as Applied;
        setData((d) => d && { ...d, appliedAt: answer.appliedAt });
      } else {
        await api.request("delete", appliedPath);
        setData((d) => d && { ...d, appliedAt: null });
      }
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 401)) setProblem("Froop couldn't save that. Try again.");
    } finally {
      setApplying(false);
    }
  }

  // Criterion 7: one key per press, reused only when that same press is retried.
  async function regenerate(retry: boolean) {
    if (!retry || pressKey.current === null) pressKey.current = newKey();
    setRequesting(true);
    setMessage(null);
    setProblem(null);
    try {
      await api.request("post", pathWith("/matches/{postingKey}/regenerate", { postingKey }), undefined, {
        "Idempotency-Key": pressKey.current,
      });
      pressKey.current = null;
      setData((d) => d && { ...d, regenerating: true });
      setMessage("Froop is making a new resume for this job.");
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        pressKey.current = null; // answered: the next press is a new request
        if (error.code === "render_in_progress") {
          setMessage("This resume is still being made. Try again shortly.");
        } else {
          setData((d) => d && { ...d, regenerating: true });
          setMessage("A new resume is already being made for this job.");
        }
      } else if (!(error instanceof ApiError && error.status === 401)) {
        // No answer, or the API failed: the press can be retried with the same key.
        setProblem("Froop couldn't start a new resume.");
      }
    } finally {
      setRequesting(false);
    }
  }

  if (loadProblem) {
    return (
      <section>
        <h1>Match</h1>
        <p role="alert">{loadProblem}</p>
        <button type="button" onClick={() => setAttempt((n) => n + 1)}>
          Try again
        </button>
        <p>
          <a href="#/matches">Back to matches</a>
        </p>
      </section>
    );
  }
  if (!data) {
    return (
      <section>
        <h1>Match</h1>
        <p role="status">Loading…</p>
      </section>
    );
  }

  const { posting } = data;
  const rendered = data.renderStatus === "rendered" && data.resume;
  return (
    <section>
      <p>
        <a href="#/matches">Back to matches</a>
      </p>
      <h1>{posting.title || "Match"}</h1>
      <p>{[posting.company, posting.location].filter(Boolean).join(" · ")}</p>
      {data.createdAt && <p>Matched {formatDate(data.createdAt)}</p>}
      {posting.applyUrl && (
        <p>
          <a href={posting.applyUrl} target="_blank" rel="noreferrer">
            Apply for this job
          </a>{" "}
          (listing from Jobicy)
        </p>
      )}

      <h2>Your resume</h2>
      {rendered ? (
        <p>
          <a href={data.resume!.url} target="_blank" rel="noreferrer" onClick={(e) => void openResume(e, data.resume!)}>
            Open resume (PDF)
          </a>
          {regenerating && <span role="status"> Regenerating…</span>}
        </p>
      ) : (
        <p>
          {DELIVERY[data.renderStatus ?? ""] ?? "There's no resume for this job yet."}
          {data.renderReason && ` (${data.renderReason})`}
          {regenerating && <span role="status"> Regenerating…</span>}
        </p>
      )}
      {data.notifyStatus && <p>{EMAIL[data.notifyStatus] ?? data.notifyStatus}</p>}
      <button type="button" disabled={regenerating || requesting} onClick={() => void regenerate(false)}>
        {requesting ? "Requesting…" : "Regenerate resume"}
      </button>
      {problem && pressKey.current !== null && !requesting && (
        <button type="button" onClick={() => void regenerate(true)}>
          Try again
        </button>
      )}
      {message && <p role="status">{message}</p>}

      {data.earlierResumes.length > 0 && (
        <>
          <h2>Earlier resumes</h2>
          <ul>
            {data.earlierResumes.map((r) => (
              <li key={r.generation}>
                <a href={r.url} target="_blank" rel="noreferrer" onClick={(e) => void openResume(e, r)}>
                  Resume version {r.generation}
                </a>
              </li>
            ))}
          </ul>
        </>
      )}

      <h2>Applied</h2>
      {data.appliedAt ? (
        <p>
          You marked this as applied on {formatDate(data.appliedAt)}.{" "}
          <button type="button" disabled={applying} onClick={() => void setApplied(false)}>
            Unmark
          </button>
        </p>
      ) : (
        <button type="button" disabled={applying} onClick={() => void setApplied(true)}>
          Mark as applied
        </button>
      )}
      {problem && <p role="alert">{problem}</p>}

      <h2>About the job</h2>
      <p style={{ whiteSpace: "pre-wrap" }}>{posting.description}</p>
    </section>
  );
}
