// WEB-T14 criterion 1: the Matches screen (WEB-009). GET /matches lists the student's matches
// newest first; "Show more" loads the next page until there are none left (WEB-006).
import { useCallback, useEffect, useState } from "react";
import type { Api } from "../api";
import { ApiError } from "../api";
import type { components } from "../api-types.gen";
import { matchHash } from "../routes";

type Summary = components["schemas"]["MatchSummary"];
type Page = components["schemas"]["MatchesOut"];

/** A page of the feed. The cursor is opaque, so it is passed back exactly as received. */
function pagePath(cursor: string | null): "/matches" {
  return (cursor === null ? "/matches" : `/matches?cursor=${encodeURIComponent(cursor)}`) as "/matches";
}

function readPage(payload: unknown): Page {
  const page = payload as Partial<Page> | null;
  if (!page || !Array.isArray(page.items)) throw new Error("Unexpected response");
  return { items: page.items, nextCursor: page.nextCursor ?? null };
}

export const RENDER_STATUS: Record<string, string> = {
  pending: "Resume being made",
  rendered: "Resume ready",
  skipped: "Resume skipped",
  failed: "Resume failed",
};

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const when = new Date(iso);
  return Number.isNaN(when.getTime()) ? "" : when.toLocaleDateString();
}

export function Matches({ api }: { api: Api }) {
  const [items, setItems] = useState<Summary[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const load = useCallback(
    async (after: string | null, replace: boolean) => {
      setLoading(true);
      setProblem(null);
      try {
        const page = readPage(await api.request("get", pagePath(after)));
        setItems((current) => (replace ? page.items : [...current, ...page.items]));
        setCursor(page.nextCursor ?? null);
        setLoaded(true);
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 401)) setProblem("Froop couldn't load your matches.");
      } finally {
        setLoading(false);
      }
    },
    [api],
  );

  useEffect(() => {
    void load(null, true);
  }, [load, attempt]);

  return (
    <section>
      <h1>Matches</h1>
      {!loaded && !problem && <p role="status">Loading…</p>}
      {loaded && items.length === 0 && (
        <p>No matches yet. Subscribe to the job feed on the Sources screen, and upload your resume.</p>
      )}
      {items.length > 0 && (
        <ol aria-label="Your matches">
          {items.map((m) => (
            <li key={m.postingKey}>
              <a href={matchHash(m.postingKey)}>{m.title || m.postingKey}</a>
              <div>
                {[m.company, m.location].filter(Boolean).join(" · ")}
                {m.createdAt && <> · {formatDate(m.createdAt)}</>}
              </div>
              <div>
                {m.renderStatus && <span>{RENDER_STATUS[m.renderStatus] ?? m.renderStatus}</span>}
                {m.appliedAt && <span> · Applied</span>}
              </div>
            </li>
          ))}
        </ol>
      )}
      {problem && (
        <>
          <p role="alert">{problem}</p>
          <button type="button" onClick={() => (loaded ? void load(cursor, false) : setAttempt((n) => n + 1))}>
            Try again
          </button>
        </>
      )}
      {loaded && cursor !== null && !problem && (
        <button type="button" disabled={loading} onClick={() => void load(cursor, false)}>
          {loading ? "Loading…" : "Show more"}
        </button>
      )}
    </section>
  );
}
