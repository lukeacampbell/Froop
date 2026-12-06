// WEB-T15: the Settings screen (WEB-009). It shows the delivery mode and the three filter
// lists from GET /me, and saves the whole settings object with PUT /me.
import { useEffect, useState, type FormEvent } from "react";
import type { Api } from "../api";
import { ApiError } from "../api";
import type { components } from "../api-types.gen";

// Every shape comes from the generated file (WEB-T11 criterion 9); none is declared here.
type Me = components["schemas"]["MeOut"];
export type SettingsValues = components["schemas"]["SettingsBody"];
/** The settings fields that hold a list of terms. */
type ListName = { [K in keyof SettingsValues]: SettingsValues[K] extends string[] ? K : never }[keyof SettingsValues];

// The limits of WEB-008 and DB-I05, checked here so a request is never sent for them (criterion 3).
export const MAX_TERMS = 20;
export const MAX_TERM_LENGTH = 60;

const MODES: { value: string; label: string }[] = [
  { value: "instant", label: "Instant: an email for each match" },
  { value: "hourly", label: "Hourly digest" },
  { value: "daily", label: "Daily digest" },
];

const LISTS: { name: ListName; label: string; hint?: string }[] = [
  {
    name: "titleIncludes",
    label: "Title includes",
    hint: "An empty list matches every posting, whatever its title.",
  },
  { name: "titleExcludes", label: "Title excludes" },
  { name: "locationIncludes", label: "Location includes" },
];

/** Why `term` can't be added to `terms`, or null when it can. Mirrors the API's rules (WEB-008). */
export function termProblem(terms: string[], term: string): string | null {
  const trimmed = term.trim();
  if (!trimmed) return "Enter a term to add.";
  if (trimmed.length > MAX_TERM_LENGTH) return `A term can be at most ${MAX_TERM_LENGTH} characters.`;
  if (terms.length >= MAX_TERMS) return `A list can hold at most ${MAX_TERMS} terms.`;
  if (terms.some((existing) => existing.toLowerCase() === trimmed.toLowerCase())) return "That term is already in the list.";
  return null;
}

function readSettings(payload: unknown): SettingsValues {
  const settings = (payload as Partial<Me> | null)?.settings as Partial<SettingsValues> | undefined;
  if (
    !settings ||
    typeof settings.deliveryMode !== "string" ||
    !Array.isArray(settings.titleIncludes) ||
    !Array.isArray(settings.titleExcludes) ||
    !Array.isArray(settings.locationIncludes)
  ) {
    throw new Error("Unexpected response");
  }
  return {
    deliveryMode: settings.deliveryMode,
    titleIncludes: [...settings.titleIncludes],
    titleExcludes: [...settings.titleExcludes],
    locationIncludes: [...settings.locationIncludes],
  };
}

function TermList({
  name,
  label,
  hint,
  terms,
  disabled,
  onChange,
}: {
  name: ListName;
  label: string;
  hint?: string;
  terms: string[];
  /** True while a save is in flight, so the response can't overwrite an edit made meanwhile. */
  disabled: boolean;
  onChange: (terms: string[]) => void;
}) {
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);

  function add(event: FormEvent) {
    event.preventDefault();
    if (disabled) return;
    const found = termProblem(terms, draft);
    if (found) {
      setProblem(found);
      return;
    }
    onChange([...terms, draft.trim()]);
    setDraft("");
    setProblem(null);
  }

  return (
    <fieldset>
      <legend>{label}</legend>
      {hint && <p className="hint">{hint}</p>}
      {terms.length === 0 ? (
        <p className="hint">No terms.</p>
      ) : (
        <ul aria-label={`${label} terms`}>
          {terms.map((term) => (
            <li key={term}>
              <span>{term}</span>{" "}
              <button type="button" aria-label={`Remove ${term} from ${label}`} disabled={disabled} onClick={() => onChange(terms.filter((t) => t !== term))}>
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {/* A nested <form> isn't allowed, so the add control is a group, and Enter adds the term. */}
      <div role="group" aria-label={`Add to ${label}`}>
        <input
          aria-label={`New term for ${label}`}
          name={name}
          value={draft}
          maxLength={MAX_TERM_LENGTH}
          disabled={disabled || terms.length >= MAX_TERMS}
          onChange={(event) => {
            setDraft(event.target.value);
            setProblem(null);
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter") add(event);
          }}
        />{" "}
        <button type="button" disabled={disabled || terms.length >= MAX_TERMS} onClick={add}>
          Add
        </button>
        <span className="hint"> {terms.length} of {MAX_TERMS} terms</span>
      </div>
      {problem && <p role="alert">{problem}</p>}
    </fieldset>
  );
}

export function Settings({ api }: { api: Api }) {
  const [settings, setSettings] = useState<SettingsValues | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoadFailed(false);
    api
      .request("get", "/me")
      .then((payload) => {
        if (!cancelled) setSettings(readSettings(payload));
      })
      .catch(() => {
        if (!cancelled) setLoadFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [api, attempt]);

  function change(next: SettingsValues) {
    setSettings(next);
    setSaved(false);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!settings) return;
    setSaving(true);
    setSaved(false);
    setSaveError(null);
    try {
      // The whole settings object, as WEB-I01 says (criterion 4).
      const payload = await api.request("put", "/me", settings);
      setSettings(readSettings(payload));
      setSaved(true);
    } catch (error) {
      // A 400 shows the API's message; the form keeps what the student entered.
      setSaveError(
        error instanceof ApiError && error.status === 400
          ? error.message
          : "Your settings couldn't be saved. Try again.",
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section>
      <h1>Settings</h1>
      {loadFailed && (
        <>
          <p role="alert">Your settings couldn't be loaded.</p>
          <button onClick={() => setAttempt((n) => n + 1)}>Try again</button>
        </>
      )}
      {!settings && !loadFailed && <p role="status">Loading…</p>}
      {settings && (
        <form onSubmit={(event) => void save(event)}>
          <p>Choose how you hear about new matches, and which postings count as one.</p>
          <fieldset>
            <legend>Delivery</legend>
            {MODES.map((mode) => (
              <label key={mode.value}>
                <input
                  type="radio"
                  name="deliveryMode"
                  value={mode.value}
                  checked={settings.deliveryMode === mode.value}
                  disabled={saving}
                  onChange={() => change({ ...settings, deliveryMode: mode.value })}
                />{" "}
                {mode.label}
                <br />
              </label>
            ))}
          </fieldset>
          {LISTS.map((list) => (
            <TermList
              key={list.name}
              name={list.name}
              label={list.label}
              hint={list.hint}
              terms={settings[list.name]}
              disabled={saving}
              onChange={(terms) => change({ ...settings, [list.name]: terms })}
            />
          ))}
          <button type="submit" disabled={saving}>
            {saving ? "Saving…" : "Save settings"}
          </button>
          {saved && <p role="status">Settings saved.</p>}
          {saveError && <p role="alert">{saveError}</p>}
        </form>
      )}
    </section>
  );
}
