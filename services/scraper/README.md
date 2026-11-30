# Job discovery

## AWS discovery worker (JDM-T12)

`dynamo_discovery.py` and `handler.py` implement durable cloud discovery with the
same Jobicy adapter. Terraform provisions the container Lambda, hourly schedule,
SQS retries/DLQ, narrow runtime permissions and alarms against an existing shared
table. See [AWS setup, schema, recovery and validation](../../infra/README.md).
The deployment workflow is written but has not run. The schedule starts disabled.

Cloud tests need `requirements-dev.txt` and `libs` on `PYTHONPATH`; the local
SQLite/Greenhouse commands below still require only the standard library.

## Jobicy collector (JDM-T11)

The intended deployed source is now **Jobicy**, replacing scheduled polling of
the Greenhouse company catalog. This implementation runs locally, uses the free
public endpoint, and requires Python 3.12+ with no additional packages or keys.
It makes no AWS calls. The Greenhouse tools below remain usable locally.

From the repository root, run:

```powershell
python services/scraper/jobicy.py poll
python services/scraper/jobicy.py pending
```

On Luke's machine, if `python` is unavailable:

```powershell
& "$env:LOCALAPPDATA/froop-python-3.12/python.exe" services/scraper/jobicy.py poll
& "$env:LOCALAPPDATA/froop-python-3.12/python.exe" services/scraper/jobicy.py pending
```

The first command requests up to 20 pages (100 jobs per page), with sequential,
spaced requests. Each complete, validated page is saved atomically to the ignored
`services/scraper/jobicy-state.sqlite3` file. Keep that file between runs: deleting
it resets discovery history. SQLite is only this local harness's checkpoint;
production still uses the team's agreed DynamoDB architecture.

Example poll output:

```json
{"status": "complete", "pages": 2, "baselineComplete": true}
```

`checkpointed` means more pages remain; run `poll` again to resume. `cooldown`
means the last pass started less than an hour ago; no network request was made.
An unfinished pass can resume immediately. `--max-pages 1` is a small smoke test.
`--state PATH` selects an independent local state file (use the same path for
both commands). Errors go to stderr and exit with code 1; saved pages survive.

The first **complete** traversal establishes a baseline and emits no new jobs.
After an hour, run `poll` again: previously unseen IDs are saved as pending jobs.
`pending` prints those saved records, for example:

```json
[
  {
    "postingKey": "jobicy.123456",
    "provider": "jobicy",
    "jobPostId": 123456,
    "title": "Software Engineer",
    "company": "Example",
    "location": "USA",
    "applyUrl": "https://jobicy.com/jobs/123456-software-engineer",
    "description": "Build APIs.",
    "publishedAt": "2026-11-27 12:00:00",
    "attribution": "Jobicy"
  }
]
```

That example is illustrative. Initially the real output is `[]`. Reading pending
jobs does **not** consume them: repeated reads intentionally return the same
records until a future downstream integration acknowledges durable work. These
are engineering candidates, not yet user-filtered SWE matches or sent emails.
Descriptions are data output for local inspection, not production log entries.

### Decisions and reasons

- **One shared engineering feed:** request
  `https://jobicy.com/api/jobs?count=100&industry=engineering`, then follow cursors.
  Request volume scales with feed pages rather than companies or users. Apply
  location, title, and experience preferences downstream; don't silently assume
  everyone is USA-only or an intern.
- **Hourly new passes:** respect the provider's recommended automated cadence.
  The eventual schedule should run away from minute zero. This CLI does not
  install a scheduler. It uses a one-second minimum request gap and bounded
  retries for 429, 5xx, and transport failures; long Retry-After values fail for a
  later retry instead of occupying a worker. No redirects or paid API key.
- **Quiet baseline and durable IDs:** avoid an initial backlog of emails and
  repeated work. Expired/rejected cursors restart the traversal without clearing
  deduplication or prematurely completing a baseline.
- **Keep Jobicy links and attribution:** free responses link to Jobicy; direct
  ATS links are a paid option that this code does not use.
- **Never infer closure from absence:** the discovery window is seven days.
  Existing jobs remain stored; active/closed status checks are a separate future
  integration. An outage longer than the window can miss jobs.

Coverage is remote jobs listed by Jobicy, not every employer or every SWE opening.
The provider documents a publication delay (the pagination section says three
hours); adding our hourly cadence means this is not immediate employer-post alerts.
See the [official API documentation](https://jobicy.com/jobs-rss-feed).

### Validation and next steps

Run all scraper tests from the repository root:

```powershell
python -m pip install -r services/scraper/requirements-dev.txt
$env:PYTHONPATH = "libs"
python -m unittest discover -s services/scraper -p "test_*.py"
```

The 12 Jobicy tests cover baseline/resume, durable pending records, deduplication,
cursor expiry/rejection/cycles, cooldown, atomic rejection of malformed pages,
concurrent writers, HTML conversion, response limits, redirects, and retries.
Together with Greenhouse, catalog and cloud discovery tests, 53 tests pass locally. Live testing
also completed a three-page baseline containing 246 jobs, with zero pending alerts. These are local checks, not a CI result.

Update 2026-11-29: the DynamoDB worker and deployment configuration are now
implemented under JDM-T12. Shared Jobicy contract adoption and account setup
remain deployment prerequisites. Next implement the consumer of pending jobs:
user filtering and idempotent matching work, then bank ranking, PDF rendering,
and recoverable notification delivery. No AWS resources have been deployed.

## Greenhouse adapter (JDM-T01, local tool)

This is Froop's first working component: give it one company's Greenhouse board,
and it fetches that board's current jobs and prints them as JSON. It does not yet
save jobs, match a resume, or run on a schedule. A separate batch checker can
verify the company catalog and save check results.

Python 3.12+, standard library only. No API key or AWS account is required.

## Pick a board

A board token identifies one company's job board. For example, the token in
`https://job-boards.greenhouse.io/discord` is `discord`. It is not an API key.

The company source is Luke's supplied [companies.csv](data/companies.csv), copied
unchanged into the repository so the project does not depend on his Downloads
folder. It contains 7,363 unique Greenhouse boards with company names, slugs and
board URLs. Each slug matches the validated token in its URL.

The full machine-readable candidate catalog is [catalog.json](catalog.json).
It preserves company names and board URLs and adds API URLs and verification
status. Choose a previously checked board from the [catalog summary](catalog.md).
Only `status: "verified"` means the board returned nonempty jobs that passed our
adapter at `checkedAt`; `unverified` means imported, not fetched. Existing live
results were retained, and 20 new boards were sampled: 18 passed with jobs and two
were empty. The other new boards were not polled during import.

[catalog-checks.json](catalog-checks.json) retains results and timestamps for all
checked candidates, including old candidates absent from this CSV. This catalog
is not yet wired into automatic polling; the CLI still takes one token or URL.

Pass a token or the company's Greenhouse board URL to the command, not the
`boards-api.greenhouse.io` API URL shown in the catalog.

## Run it locally

On Luke's current Windows setup, an isolated Python runtime is available under
`%LOCALAPPDATA%\froop-python-3.12`. Open PowerShell and run:

```powershell
cd "$env:USERPROFILE\Documents\froop"
& "$env:LOCALAPPDATA\froop-python-3.12/python.exe" services/scraper/greenhouse.py discord
```

Replace `discord` with another token, such as `figma` or `airbnb`. Each command
fetches one board. With a normal Python 3.12+ installation, from the repository
root you can instead run:

```powershell
python services/scraper/greenhouse.py YOUR_BOARD_TOKEN
python services/scraper/greenhouse.py https://job-boards.greenhouse.io/YOUR_BOARD_TOKEN
```

## What the output looks like

This is an illustrative example, not a current Discord listing. Actual jobs and
counts change whenever the company updates its board.

```json
{
  "jobs": [
    {
      "job_post_id": "1234567",
      "title": "Software Engineer Intern",
      "location": "San Francisco, CA",
      "apply_url": "https://job-boards.greenhouse.io/discord/jobs/1234567",
      "description": "Join our engineering team. Build and improve product features."
    }
  ],
  "total": 1
}
```

| Field | Meaning |
|---|---|
| `jobs` | All validated job posts returned by this board; not filtered to internships. |
| `job_post_id` | Greenhouse's post ID as a string. Use it together with the board token for identity. |
| `title` | Job title as plain text. |
| `location` | The provider's location text; not a normalized city or remote-work classification. |
| `apply_url` | Where the user can view/apply for this job. The adapter does not visit it. |
| `description` | Description converted from HTML to plain text. Real descriptions can be long. |
| `total` | Number of jobs in the returned list. |

To save the output and read it in Notepad:

```powershell
& "$env:LOCALAPPDATA\froop-python-3.12/python.exe" services/scraper/greenhouse.py discord |
    Set-Content -Encoding utf8 "$env:TEMP\froop-discord-jobs.json"
if ($LASTEXITCODE -eq 0) {
    notepad "$env:TEMP\froop-discord-jobs.json"
}
```

This saves a snapshot in your temporary folder. It is not Froop's database.

## Success and failure

The command prints normalized jobs as JSON. Failure writes a short error to stderr
and exits with code 1; a successful empty board returns an empty list and code 0.
For example, a successful board with no postings returns:

```json
{"jobs": [], "total": 0}
```

A nonexistent board may instead print:

```text
Poll failed: Greenhouse returned HTTP 404
```

Check `$LASTEXITCODE` immediately after running the command: `0` means success,
`1` means the poll failed. A failed poll does not produce a partial list of jobs
and must never be interpreted as an empty board.

| Error | What to check |
|---|---|
| Invalid board URL / expected board token | Use a token or recognized Greenhouse board URL, without query parameters. |
| HTTP 404 | The token may be wrong, retired, or no longer served by Greenhouse. |
| Response exceeds size limit | Descriptions exceeded the current 5 MiB limit. Some large boards are recorded this way in `catalog-checks.json`. |
| Invalid HTTPS apply URL | At least one posting did not meet our current application-link contract. The entire poll fails. |
| Timeout / repeated HTTP 429 or 5xx | The request could not finish within the retry limits. Try again later. |

## Check the full company catalog

From the repository root, first try a small batch:

```powershell
& "$env:LOCALAPPDATA\froop-python-3.12/python.exe" services/scraper/check_catalog.py --limit 10
```

Then check all remaining unverified boards:

```powershell
& "$env:LOCALAPPDATA\froop-python-3.12/python.exe" services/scraper/check_catalog.py
```

With a normal Python installation, use `python services/scraper/check_catalog.py`.
The defaults are three concurrent workers, at least half a second between new
board checks, and the adapter's existing request/size/retry limits. This limits
concurrent downloads without changing what counts as a valid response. Thousands
of boards can take an hour or longer depending on response times and retries.

Example progress (illustrative):

```text
Checking 7,181 boards; 3 workers; mode=unverified
[1/7181] examplecompany: verified (12 jobs)
[2/7181] anothercompany: empty (0 jobs)
[3/7181] largecompany: check_failed (Response exceeds size limit)
```

Results can finish in a different order than the input list. A failed company
does not stop other checks. No job descriptions are saved by the batch checker.

**Stop and resume:** press Ctrl+C once. Already recorded results are saved;
in-flight requests may take time to finish before the process exits. Run the same
default command later to continue with unverified boards. In-flight results that
were not recorded are checked again. Even after a forced close, the next run
replays saved progress and repairs an incomplete final progress-log write.

**Files updated:** all live results are appended and flushed to
`catalog-progress.jsonl` after each check. Every 25 results and at exit, the checker
refreshes `catalog.json`, `catalog-checks.json`, and `catalog.md`. Keep the progress
file: it is the recovery record when the JSON summaries lag behind. Only one
checker may run against this catalog at a time; the OS lock releases after exit
or a crash, so the leftover `.catalog-check.lock` file does not prevent resuming.

Completed failures are skipped on a default resume. To retry only failed boards:

```powershell
& "$env:LOCALAPPDATA\froop-python-3.12/python.exe" services/scraper/check_catalog.py --mode failed
```

Use `--mode all` to explicitly recheck every board, including prior successes and
empty boards. Re-running `--mode all` starts another full recheck; default resume
applies to unverified boards. Add `--limit 20` for a smaller run or `--workers 1`
to reduce concurrency (allowed range: 1–5).

Exit code `0` means the batch finished, even if some companies failed; inspect the
saved statuses for those. Exit code `130` means interrupted, and `1` means the
checker could not operate normally, such as a file or lock error. This is a local
verification command, not the future AWS discovery scheduler.

## Run the automated tests

The suite now includes batch-checker tests for resume, interruption recovery,
selection modes, corrupt progress files and preventing simultaneous runs.

These tests run offline using simulated responses. They check source validation,
HTML conversion, malformed/partial responses, size limits, retries, and deadlines.
They do not poll the company catalog.

For the full suite, install the dev requirements and set `PYTHONPATH=libs` as
shown in the [deployment runbook](../../infra/README.md#local-validation).
Luke's isolated test runtime is already configured in a separate dependency folder:

```powershell
& "$env:LOCALAPPDATA/froop-python-3.12/python.exe" -c "import sys,os,unittest; sys.path[:0]=[os.path.join(os.environ['LOCALAPPDATA'],'froop-test-deps'),'services/scraper','libs']; s=unittest.defaultTestLoader.discover('services/scraper',pattern='test_*.py'); r=unittest.TextTestRunner(verbosity=1).run(s); sys.exit(not r.wasSuccessful())"
```

Expected summary: `Ran 53 tests ... OK`. Tests use Moto/fakes, not a real AWS account.

Fetching `discord` separately is a live smoke check: it verifies network access
and that a real provider response works with the adapter today.

## Using the adapter from Python

`GreenhouseClient.fetch(source)` also returns an immutable tuple of `Job` records
for later integration. An application URL is returned as data, never fetched.
Consumers must escape plain text when displaying it in HTML.

## Greenhouse deployment status

The catalog and board checker are now local utilities. Do not schedule the full
catalog as the production discovery source. Follow the Jobicy next steps above
and JDM-013/Q07 for the source migration.

## Decisions and reasoning

- Use the public Job Board API with `content=true`, not authenticated Harvest.
  This is the retained local Greenhouse adapter and needs no credentials.
- Use the job post `id`, not `internal_job_id`, to preserve posting identity.
- Reject every redirect. Constructing one fixed API endpoint is simpler than
  following provider redirects and keeps user-supplied hosts out of requests.
- Validate the entire response, including `meta.total`, before returning any jobs.
  A malformed or truncated poll must not look like removed postings.
- Defaults: 10-second request timeout, 5 MiB body, three attempts and a 35-second
  polling budget. Retry 429, 5xx and transport failures; honor Retry-After when it
  fits the remaining budget, otherwise fail for a future poll. OS DNS resolution
  can outlast socket timeouts; a future Lambda must also impose its hard timeout.
- No persistence, queues, availability updates or AWS deployment in this task.
  Those belong to JDM-T02 onward and retain their separate planning dependencies.

Provider reference: https://docs.greenhouse.io/job-board.html (checked 2026-11-23).
