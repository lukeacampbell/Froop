// WEB-T13: the Sources screen (WEB-009, WEB-015). It shows the one Jobicy feed from
// GET /sources, and lets the student subscribe and unsubscribe. Nothing here adds a board,
// deletes a source, or refreshes the feed (criterion 5): the worker checks it hourly for everyone.
import { useEffect, useState } from "react";
import type { Api } from "../api";
import { ApiError, pathWith } from "../api";
import type { components } from "../api-types.gen";

// Every shape comes from the generated file (WEB-T11 criterion 9); none is declared here.
type Source = components["schemas"]["SourceOut"];
type SourcesPayload = components["schemas"]["SourcesOut"];

function readSources(payload: unknown): Source[] {
  const catalog = (payload as Partial<SourcesPayload> | null)?.catalog;
  if (!Array.isArray(catalog)) throw new Error("Unexpected response");
  return catalog;
}

/** "When it was last checked" (criterion 1), shown in the student's own time zone. */
function LastChecked({ at }: { at: string | null | undefined }) {
  if (!at) return <>Not checked yet</>;
  const when = new Date(at);
  if (Number.isNaN(when.getTime())) return <>Not checked yet</>;
  return <time dateTime={at}>{when.toLocaleString()}</time>;
}

function SourceCard({ api, initial }: { api: Api; initial: Source }) {
  const [subscribed, setSubscribed] = useState(initial.subscribed);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  async function change(subscribe: boolean) {
    // The button is disabled while a request is out, so two can't race (criterion 3).
    setBusy(true);
    setNotice(null);
    setProblem(null);
    const path = pathWith("/subscriptions/{sourceId}", { sourceId: initial.sourceId });
    try {
      if (subscribe) await api.request("post", path);
      else await api.request("delete", path);
      setSubscribed(subscribe);
      setNotice(subscribe ? "Subscribed." : "Unsubscribed.");
    } catch (error) {
      if (subscribe && error instanceof ApiError && error.status === 409) {
        // Criterion 4: already subscribed is the state the student asked for, not an error.
        setSubscribed(true);
        setNotice("You're already subscribed.");
      } else if (!(error instanceof ApiError && error.status === 401)) {
        // A 401 has already sent the student to sign in.
        setProblem(subscribe ? "Froop couldn't subscribe you. Try again." : "Froop couldn't unsubscribe you. Try again.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <article aria-labelledby={`source-${initial.sourceId}`}>
      <h2 id={`source-${initial.sourceId}`}>{initial.displayName}</h2>
      <p>Remote engineering jobs. Listings come from Jobicy.</p>
      <dl>
        <dt>Status</dt>
        <dd>{subscribed ? "Subscribed" : "Not subscribed"}</dd>
        <dt>Last checked</dt>
        <dd>
          <LastChecked at={initial.lastSuccessAt} />
        </dd>
        {initial.lastErrorCode && (
          <>
            <dt>Last error</dt>
            <dd>{initial.lastErrorCode}</dd>
          </>
        )}
      </dl>
      <button type="button" disabled={busy} onClick={() => void change(!subscribed)}>
        {subscribed ? "Unsubscribe" : "Subscribe"}
      </button>
      {notice && <p role="status">{notice}</p>}
      {problem && <p role="alert">{problem}</p>}
    </article>
  );
}

export function Sources({ api }: { api: Api }) {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    setLoadFailed(false);
    setSources(null);
    api
      .request("get", "/sources")
      .then((payload) => {
        if (!cancelled) setSources(readSources(payload));
      })
      .catch((error: unknown) => {
        if (cancelled || (error instanceof ApiError && error.status === 401)) return;
        setLoadFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [api, attempt]);

  return (
    <section>
      <h1>Sources</h1>
      <p>
        Froop checks one job feed every hour. Subscribe to get matches from it. Job listings come from{" "}
        <a href="https://jobicy.com" target="_blank" rel="noreferrer">
          Jobicy
        </a>
        .
      </p>
      {loadFailed ? (
        <>
          <p role="alert">Froop couldn't load the feed.</p>
          <button type="button" onClick={() => setAttempt((n) => n + 1)}>
            Try again
          </button>
        </>
      ) : sources === null ? (
        <p role="status">Loading…</p>
      ) : sources.length === 0 ? (
        <p>No feed is available right now.</p>
      ) : (
        sources.map((source) => <SourceCard key={source.sourceId} api={api} initial={source} />)
      )}
    </section>
  );
}
