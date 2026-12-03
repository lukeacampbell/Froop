// WEB-T11 criterion 5 (the route table).
import { describe, expect, it } from "vitest";
import { matchHash, NAV, parseHash } from "./routes";

describe("criterion 5: hash routes", () => {
  it("has a hash for each of the five screens", () => {
    expect(parseHash("#/resume")).toEqual({ screen: "resume" });
    expect(parseHash("#/sources")).toEqual({ screen: "sources" });
    expect(parseHash("#/matches")).toEqual({ screen: "matches" });
    expect(parseHash("#/matches/jobicy.123")).toEqual({ screen: "match", postingKey: "jobicy.123" });
    expect(parseHash("#/settings")).toEqual({ screen: "settings" });
  });

  it("falls back to Matches for anything else", () => {
    for (const hash of ["", "#", "#/", "#/nope", "#/resume/extra", "#/matches/a/b"]) {
      expect(parseHash(hash)).toEqual({ screen: "matches" });
    }
  });

  it("round-trips a posting key through the hash", () => {
    expect(parseHash(matchHash("jobicy.42"))).toEqual({ screen: "match", postingKey: "jobicy.42" });
  });

  it("uses only hash links in the navigation", () => {
    for (const item of NAV) expect(item.hash.startsWith("#/")).toBe(true);
  });
});
