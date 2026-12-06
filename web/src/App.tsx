// WEB-T11: the dashboard's shell. Sign in first, then GET /me, then a screen.
import { useEffect, useState } from "react";
import type { Api } from "./api";
import { ApiError } from "./api";
import type { Auth } from "./auth";
import { DEFAULT_HASH, NAV, useHashRoute, type Route } from "./routes";
import { Match } from "./screens/Match";
import { Matches } from "./screens/Matches";
import { Resume } from "./screens/Resume";
import { Settings } from "./screens/Settings";
import { Sources } from "./screens/Sources";

type Status = "starting" | "redirecting" | "ready" | "failed";

export interface AppProps {
  auth: Auth;
  api: Api;
}

function Screen({ route, api }: { route: Route; api: Api }) {
  switch (route.screen) {
    case "resume":
      return <Resume api={api} />;
    case "sources":
      return <Sources api={api} />;
    case "matches":
      return <Matches api={api} />;
    case "match":
      return <Match key={route.postingKey} api={api} postingKey={route.postingKey} />;
    case "settings":
      return <Settings api={api} />;
  }
}

export function App({ auth, api }: AppProps) {
  const [status, setStatus] = useState<Status>("starting");
  const [attempt, setAttempt] = useState(0);
  const route = useHashRoute();

  useEffect(() => {
    let cancelled = false;
    async function start() {
      setStatus("starting");
      try {
        if (auth.isCallback()) {
          const returnTo = await auth.completeSignIn();
          window.location.hash = returnTo || DEFAULT_HASH;
        }
        if (!(await auth.getAccessToken())) {
          if (!cancelled) setStatus("redirecting");
          await auth.signIn(window.location.hash);
          return;
        }
        // Criterion 4: GET /me on every load, before any screen is shown.
        await api.getMe();
        if (!cancelled) setStatus("ready");
      } catch (error) {
        if (cancelled) return;
        // A 401 has already sent the student to sign in (see main.tsx).
        setStatus(error instanceof ApiError && error.status === 401 ? "redirecting" : "failed");
      }
    }
    void start();
    return () => {
      cancelled = true;
    };
  }, [auth, api, attempt]);

  if (status === "starting") return <p role="status">Loading…</p>;
  if (status === "redirecting") return <p role="status">Taking you to sign in…</p>;
  if (status === "failed") {
    return (
      <main>
        <p role="alert">Froop couldn't load your account.</p>
        <button onClick={() => setAttempt((n) => n + 1)}>Try again</button>
        <button onClick={() => void auth.signOut()}>Sign out</button>
      </main>
    );
  }

  return (
    <>
      <header>
        <strong>Froop</strong>
        <nav aria-label="Screens">
          {NAV.map((item) => (
            <a key={item.hash} href={item.hash} aria-current={window.location.hash === item.hash ? "page" : undefined}>
              {item.label}
            </a>
          ))}
        </nav>
        <button onClick={() => void auth.signOut()}>Sign out</button>
      </header>
      <main>
        <Screen route={route} api={api} />
      </main>
    </>
  );
}
