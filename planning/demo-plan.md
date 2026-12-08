# Demo plan: ideas (not agreed)

A place to collect ideas for the final demo (due 2026-12-09). Nothing here is decided: the group picks the content together. Add ideas freely; keep each to one line.

## 1. Planning and workflow
- Planning-first repository: phases, area owners, `Proposed` vs `Accepted`, and why code traces to a task ID.
- One contract change end to end: an Open Question, its decision, the interface edit, then the code PR.
- The git workflow: task branches, draft PRs, one non-author review, squash merge, the latest-`main` hook.
- How AI agents were used under the same rules (area `AGENTS.md` files, reconcile at session start and end, one PR per task).
- The README Project status view and the AWS deploy tracker as the live picture of progress.

## 2. Website operation
Owner: Graham Cohick (chosen 2026-12-08). Draft walk-through, written 2026-12-08 for Graham Cohick; the group has not agreed it. About 5 minutes.

**Before the demo**
- Use a dev student account whose email is one of the verified SES addresses; sign in once beforehand so the first-sign-in password step is done.
- Upload the demo `.tex` and subscribe the day before, so matches and PDFs already exist; have a second `.tex` ready for the live upload.
- Open the dashboard, the `froop-dev` CloudWatch dashboard and the latest Deploy run in separate tabs.

**Walk-through**
1. Sign in: open the dashboard address signed out, land on the Cognito hosted UI, sign in, return to the dashboard. Say: code flow with PKCE, no token in the URL, and the API takes the student's identity only from the token.
2. Settings: show delivery (instant, hourly digest, daily digest) and the title and location filters; change one, save, reload to show it stuck.
3. Resume: upload a `.tex`; the experience bank appears with the student's own bullets, word for word. Say: the file is parsed as text and never run, and files over 1 MB or with commands Froop doesn't allow are refused.
4. Sources: the Jobicy remote engineering feed, its status and when it was last checked; Subscribe and Unsubscribe.
5. Matches: the list with each match's resume state ("Resume ready", "Resume being made"); open one.
6. One match: the posting with its Jobicy attribution, the email state, and the resume link; open the one-page PDF. Say: the link is signed for that student and expires after 15 minutes.
7. Behind the scenes (one minute): the CloudWatch dashboard, and a Deploy run that built and published the page being shown (the served `version.json` names the commit).

**If something fails live**
- Sign-in or the API is down: show the same screens from the recorded smoke test evidence in the deploy tracker (AWS-37, AWS-38, AWS-41).
- The live upload is slow to parse: switch to the bank uploaded the day before.
- No new match appears: use the matches made beforehand; ranking is by keyword because the account has no Bedrock quota (Luke's Challenges section explains it).

**Leave out**
- "Regenerate resume", until a live regeneration has been checked on dev (JDM-T09, SYS-TC-09).
- Deleting the experience bank on stage: it works (AWS-43), but it removes the demo data.

## 3. Challenges
Owner: Luke Campbell (2026-12-08). Show why Jobicy replaced per-company polling and how the team verified keyword ranking when Bedrock quota was unavailable.
- Lambda rejected multi-platform image indexes (BuildKit attestations) until `--provenance=false --sbom=false`.
- GitHub's immutable OIDC subject broke the CI role trust on the first deploy.
- Never changing the student's words: verbatim bullets, uploaded LaTeX never run, a sanitizer, and one-page fitting.
- Cost control on a free plan: Bedrock spend reservations, caps and alarms, the monthly budget.
- Coordinating three owners: stacked PRs, squash-merge conflicts, duplicate PRs, and keeping planning and code in step.
- Switching discovery from Greenhouse to Jobicy mid-project.
