# Web App and API AGENTS.md

Owner: Graham Cohick
Contributors: —

This file is the working agreement for agents in the web-app-and-api area. It explains how to find your way around the area and what you may do here. It has no design or implementation content. That lives in `architecture.md` and `implementation-plan.md`.

The rules in `planning/AGENTS.md` and `planning/architecture/AGENTS.md` apply here. This file only adds what's specific to this area.

## Purpose

Web App and API is how a student gets into Froop and uses it: signing in, uploading a resume, choosing which job boards to follow, setting how they want to hear about matches, and looking back at each match and the resume made for it.

## Status
Project phase: 2. Implementation (since 2026-12-02; per-task gate in `planning/AGENTS.md`)
Area state: Draft
Last reviewed: 2026-12-07

## Files

| File | Holds | Status |
|---|---|---|
| `AGENTS.md` | This guide | Current. Purpose and ground rules approved by the owner on 2026-11-18. |
| `architecture.md` | Scope, Initial Architecture, Architecture Review, Decisions, Interfaces, Open Questions, Requests From Other Areas | Draft. Scope (confirmed), Initial Architecture, Architecture Review (17 findings), Decisions WEB-001 to WEB-014 (Accepted) and WEB-015 (Accepted: one fixed Jobicy feed), Interfaces (WEB-I01 Accepted; WEB-I02 Accepted), and Open Questions have content (WEB-Q01 to WEB-Q08 answered). Requests From Other Areas is empty. |
| `architecture.drawio`, `architecture.png` | The current design diagram, embedded in `architecture.md` | Slightly out of date since 2026-12-02: the job-discovery box and its arrow still say "refresh", which WEB-015 removed. No box or arrow is added or removed. Update the two labels and re-export before the area goes to `In Review`. |
| `implementation-plan.md` | Ordered tasks with acceptance criteria | 17 tasks (WEB-T01 to WEB-T17). The API tasks WEB-T01 and WEB-T05 to WEB-T10 are Done. WEB-T02, T03, and T04 are merged and stay In Progress until they are applied. The dashboard screens WEB-T12 to WEB-T15 are Done (2026-12-06): merged, and CI runs the dashboard's lint, type check, tests, and build on `main`. WEB-T11 stays In Progress until sign-in is tried against a real Cognito user pool. WEB-T16 is In Progress: criterion 6 is Done and criterion 1 is built except the required check (OPS-T13); criteria 2, 3, and 5 wait on a Deploy run that succeeds. WEB-T17 (the posting's attribution, WEB-Q10) is Planned. |
| Code (Phase 2) | `services/api/`, `web/`, and `infra/modules/app/`. | All three are on `main`. `infra/modules/app/` is called from `infra/envs/dev` (OPS-T03) but hasn't been applied. |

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

**Check with Graham Cohick first before:**
- Changing the Scope.
- Changing an interface that another area consumes. This also needs that area's owner (see "Coordinating Across Areas" in `planning/architecture/AGENTS.md`).
- Proposing anything that adds cost or a new external service.
- Moving any item to `Accepted`, or the area to `In Review` or `Approved`.

**In Phase 2 (implementation)**, these replace the planning-only items above. The repository's `AGENTS.md` lists the rules for all code, and the Code Map of which folder belongs to which area.

*Agents may, without asking:*
- Implement a task whose status is `Planned`, exactly as its acceptance criteria say, once the group has confirmed Phase 2.
- Write unit tests for each acceptance criterion, in the code folder's own tests.
- Set the task's status to `In Progress` and `Done` in `implementation-plan.md`.
- Record a `Proposed` decision or an Open Question in `architecture.md` when the code shows that a plan is wrong or incomplete.

*Check with Graham Cohick first before:*
- Changing an acceptance criterion, or building something no task covers. Propose the change in `implementation-plan.md` first.
- Changing the shape of anything listed under Interfaces → Provides. This also needs every consumer's owner.
- Adding a third-party dependency, an AWS service, or anything that costs money.
- Editing a folder that belongs to another area (see the Code Map in the repository's `AGENTS.md`).

*Rules for this area's code:*
- **Endpoints, request and response shapes, and error codes are exactly WEB-I01.** A new field or status code is an interface change.
- **Take the `sub` only from the validated token** (WEB-005). Report another student's item as 404.
- **Use the other areas' packages:** the bank and uploads through `libs/experience_bank` (EB-I03), every table key through the key builders (DB-T02). Don't reimplement their rules (source validation is JDM-I01, upload rules are EB-I01).
- **Reject unknown request fields** with 400, and keep error messages free of resume text.
- **Never log** tokens, email addresses, or resume text.
- **The dashboard reads its settings** (API URL, Cognito client and domain) from build-time values that CI takes from Terraform outputs (OPS-012). Nothing environment-specific is hard-coded.

**Ground rules.** Every proposal in this area must uphold these:
- **The user always comes from the sign-in token,** never from the request.
- **A student can never see or change another student's data.**
- **The API carries other areas' features but doesn't redefine their rules.** Upload rules, source validation, matching, and rendering stay with the areas that own them.
- **Prefer the simplest thing the demo needs.** Anything that adds cost or a new service needs Graham Cohick's say.
