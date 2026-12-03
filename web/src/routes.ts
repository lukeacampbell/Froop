// WEB-T11 criterion 5: the five screens of WEB-009, on hash routes, with no router library.
import { useEffect, useState } from "react";

export type Route =
  | { screen: "resume" }
  | { screen: "sources" }
  | { screen: "matches" }
  | { screen: "match"; postingKey: string }
  | { screen: "settings" };

export const DEFAULT_HASH = "#/matches";

export const NAV: { hash: string; label: string }[] = [
  { hash: "#/matches", label: "Matches" },
  { hash: "#/resume", label: "Resume" },
  { hash: "#/sources", label: "Sources" },
  { hash: "#/settings", label: "Settings" },
];

/** Turn a location hash into a screen. Anything unknown falls back to Matches. */
export function parseHash(hash: string): Route {
  const parts = hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  if (parts.length === 1) {
    if (parts[0] === "resume" || parts[0] === "sources" || parts[0] === "matches" || parts[0] === "settings") {
      return { screen: parts[0] };
    }
  }
  if (parts.length === 2 && parts[0] === "matches") {
    return { screen: "match", postingKey: decodeURIComponent(parts[1]) };
  }
  return { screen: "matches" };
}

export function matchHash(postingKey: string): string {
  return `#/matches/${encodeURIComponent(postingKey)}`;
}

export function useHashRoute(): Route {
  const [hash, setHash] = useState(() => window.location.hash);
  useEffect(() => {
    const onChange = () => setHash(window.location.hash);
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return parseHash(hash);
}
