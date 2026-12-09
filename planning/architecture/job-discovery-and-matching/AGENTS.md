# Job Discovery and Matching AGENTS.md

Owner: Luke Campbell
Contributors: Ryan Fusco (the Matcher and bullet selection)

This file is the working agreement for agents in the job-discovery-and-matching area. It explains how to find your way around the area and what you may do here. It has no design or implementation content. That lives in `architecture.md` and `implementation-plan.md`.

The rules in `planning/AGENTS.md` and `planning/architecture/AGENTS.md` apply here. This file only adds what's specific to this area.

## Purpose

Discover Jobicy engineering jobs and select the student’s existing experience for a tailored resume.

## Status
Project phase: 2. Implementation (since 2026-12-02; per-task gate in `planning/AGENTS.md`)
Area state: In Implementation (every active task Done, 2026-12-09)
Last reviewed: 2026-12-07

## Files

| File | Holds | Status |
|---|---|---|
| `AGENTS.md` | This guide | Updated 2026-12-07 for deployed Jobicy discovery and ongoing Matcher implementation. |
| `architecture.md` | Scope, Initial Architecture, Architecture Review, Decisions, Interfaces, Open Questions, Requests From Other Areas | Updated through accepted Jobicy, DB-I04 revision 2, EB-I03, DEL-028, OPS-Q14, and JDM-017 Option A contracts. |
| `architecture.drawio`, `architecture.png` | The current design diagram, embedded in `architecture.md` | Updated 2026-11-18 for Greenhouse-only scope and proposed recovery flow. |
| `implementation-plan.md` | Ordered tasks with acceptance criteria | JDM-T01 to JDM-T14 (JDM-T14 Done 2026-12-08, PR #122, live on dev under accepted JDM-017 Option A; JDM-T15 declined for the course). JDM-T11/T12 are Done on dev (#98); JDM-T06 (#50) and JDM-T13 backfill (#51) merged on 2026-12-07; JDM-T07 (#105) and JDM-T08 (#117) merged. JDM-T10 is Done (#118, #120, #121, AWS-39 and AWS-40). JDM-T02 and JDM-T13 are Done (2026-12-08, scheduled runs verified on dev); JDM-T05 is Done (#124); JDM-T03 is Done (PR #127; criteria amended for the fixed feed, accepted by Luke); JDM-T09 is Done (#126; both regeneration paths verified live 2026-12-08). JDM-T06 is Done (2026-12-09; criterion 6's ranking sample set). Every active task is Done. |

Where to look:

- **What other areas need from this owner:** `architecture.md` → Requests From Other Areas. **Start here.**
- **What the area is responsible for:** `architecture.md` → Scope
- **How the area fits together right now:** `architecture.md` → Current Design Diagram
- **What other areas rely on from this area:** `architecture.md` → Interfaces → Provides
- **What this area needs from others:** `architecture.md` → Interfaces → Consumes
- **What's still undecided:** `architecture.md` → Open Questions
- **What was actually decided:** `architecture.md` → Decisions. These override the Initial Architecture.
- **What's being built, and in what order:** `implementation-plan.md`

## Working Agreement

**Agents may, without asking:**
- Transcribe the area's part of the RFC into "Initial Architecture". See "Where Each Area's Material Is" in `planning/architecture/AGENTS.md`.
- Add review findings, and draft `Proposed` decisions, interfaces, and Open Questions.
- Update `Last reviewed` after a substantive revision.

**Contributors:** an agent working for Ryan Fusco may add `Proposed` findings, decisions, interfaces, tasks, and Open Questions about the Matcher and bullet selection only. Luke Campbell accepts them.

**Check with Luke Campbell first before:**
- Changing the Scope.
- Changing an interface that another area consumes. This also needs that area's owner (see "Coordinating Across Areas" in `planning/architecture/AGENTS.md`).
- Proposing anything that adds cost or a new external service.
- Moving any item to `Accepted`, or the area to `In Review` or `Approved`.

**Ground rules:** Jobicy for intended deployed discovery; Greenhouse retained locally (JDM-013). Cross-area changes require JDM-Q07 agreement. State each decision and its reasoning. JDM-T01 has Luke's scoped Phase 2 approval (2026-11-23); other work remains subject to its existing gates. Preserve the submitted baseline; do not attribute agreement to other owners.
