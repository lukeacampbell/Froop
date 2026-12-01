# Local Greenhouse tools (JDM-T01)

This branch preserves the Greenhouse adapter, imported company catalog and
resumable checker separately from Jobicy. These tools run locally; nothing is
scheduled or deployed to AWS. Python 3.12+, standard library only, no API key.

From this worktree's repository root:

```powershell
python services/scraper/greenhouse.py discord
python services/scraper/check_catalog.py --limit 10
python -m unittest discover -s services/scraper -p "test_*.py"
```

For Luke's isolated Python runtime, replace `python` with:

```powershell
& "$env:LOCALAPPDATA/froop-python-3.12/python.exe" services/scraper/greenhouse.py discord
```

The adapter prints JSON records with job_post_id, title, location, apply_url and
plain-text description. Failures go to stderr and exit with code 1; an empty
successful board returns an empty jobs list. It does not save matches or email.

`data/companies.csv` is the original imported company list. `catalog.json` is the
machine-readable catalog; `catalog.md` summarizes results; `catalog-checks.json`
keeps the recorded verification outcomes. These are snapshots, not guarantees
that a board is still active. The checker defaults to unverified entries; use
`--mode failed` to retry failures or `--mode all` for an explicit full recheck.
Omitting `--limit` checks all entries selected by that mode.

The ignored `catalog-progress.jsonl` journal supports resuming interrupted checks.
Keep it with this local checkout; do not commit it. The checker spaces requests,
bounds concurrent workers, validates responses and snapshots its results. The
25 offline tests cover adapter validation/retries and checker recovery/locking.

The API host is fixed to boards-api.greenhouse.io. Tokens and recognized board
URLs are validated; redirects, malformed/partial pages and oversized responses
fail visibly. No credentials, browser or AWS configuration are required.

Jobicy and its deployment code live on `feature/JDM-T12-jobicy-discovery`.
