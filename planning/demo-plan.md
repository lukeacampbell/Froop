# Demo plan: ideas (not agreed)

A place to collect ideas for the final demo (due 2026-12-09). Nothing here is decided: the group picks the content together. Add ideas freely; keep each to one line.

## 1. Planning and workflow
- Planning-first repository: phases, area owners, `Proposed` vs `Accepted`, and why code traces to a task ID.
- One contract change end to end: an Open Question, its decision, the interface edit, then the code PR.
- The git workflow: task branches, draft PRs, one non-author review, squash merge, the latest-`main` hook.
- How AI agents were used under the same rules (area `AGENTS.md` files, reconcile at session start and end, one PR per task).
- The README Project status view and the AWS deploy tracker as the live picture of progress.

## 2. Website operation
Owner: Graham Cohick (chosen 2026-12-08). The content below is still ideas, not agreed.
- Live walk-through on dev: sign in through Cognito, the dashboard, Settings, sources.
- Upload a `.tex` resume and show the parsed experience bank (if the parser is deployed by then).
- A match with its tailored one-page PDF through a signed CloudFront link (if the Matcher lands).
- Behind the scenes: CloudWatch logs or dashboard, the DynamoDB items, a CI run that deploys on merge.

## 3. Challenges
Owner: Luke Campbell (2026-12-08). Show why Jobicy replaced per-company polling and how the team verified keyword ranking when Bedrock quota was unavailable.
- Lambda rejected multi-platform image indexes (BuildKit attestations) until `--provenance=false --sbom=false`.
- GitHub's immutable OIDC subject broke the CI role trust on the first deploy.
- Never changing the student's words: verbatim bullets, uploaded LaTeX never run, a sanitizer, and one-page fitting.
- Cost control on a free plan: Bedrock spend reservations, caps and alarms, the monthly budget.
- Coordinating three owners: stacked PRs, squash-merge conflicts, duplicate PRs, and keeping planning and code in step.
- Switching discovery from Greenhouse to Jobicy mid-project.
