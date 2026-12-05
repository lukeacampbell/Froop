# Job discovery

## AWS discovery worker (JDM-T12)

`dynamo_discovery.py` and `handler.py` implement durable cloud discovery with the
same Jobicy adapter. Terraform provisions the container Lambda, hourly schedule,
SQS retries/DLQ, narrow runtime permissions and alarms against an existing shared
table. See [AWS setup, schema, recovery and validation](../../infra/README.md).
The deployment workflow is written but has not run. The schedule starts disabled.

Cloud tests need `requirements-dev.txt` and `libs` on `PYTHONPATH`; the local
SQLite commands below still require only the standard library.

## Jobicy collector (JDM-T11)

The intended deployed source is now **Jobicy**, replacing scheduled polling of
the Greenhouse company catalog. This implementation runs locally, uses the free
public endpoint, and requires Python 3.12+ with no additional packages or keys.
It makes no AWS calls. Greenhouse is maintained separately on `feature/JDM-T01-greenhouse-local`.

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
    "publishedAt": "2026-11-27T12:00:00Z",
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
The Jobicy branch has 32 offline tests (adapter, description conversion and cloud discovery). Live testing
also completed a three-page baseline containing 246 jobs, with zero pending alerts. These are local checks, not a CI result.

Update 2026-11-29: the DynamoDB worker and deployment configuration are now
implemented under JDM-T12. Shared Jobicy contract adoption and account setup
remain deployment prerequisites. Next implement the consumer of pending jobs:
user filtering and idempotent matching work, then bank ranking, PDF rendering,
and recoverable notification delivery. No AWS resources have been deployed.

## Planning requests

See [JDM-Q07 and the owner-specific requests](../../planning/architecture/job-discovery-and-matching/architecture.md#jobicy-change-requests-2026-12-01)
for API/settings, database, operations, delivery and shared scope changes awaiting
review. Existing contracts are not silently replaced. Greenhouse tools and catalog
data are excluded from this branch and preserved on `feature/JDM-T01-greenhouse-local`.
