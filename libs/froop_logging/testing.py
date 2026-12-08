"""OPS-T17: canary text for log privacy tests (EB-TC-14, DEL-TC-11, WEB-TC-14, SYS-TC-14).

Each service's `test_log_privacy.py` feeds these through its handler, captures every line it
writes (the injected logger, stdout, stderr, and Python logging), and checks with `leaks` that no
canary got through. A canary is matched by one distinctive marker, not its whole text, so a
truncated or partly scrubbed leak is still caught.

The live scan (`scripts/log_privacy_scan.py`) searches CloudWatch for the same markers.
"""

RESUME_PHRASE = "Zanzibarquokka telemetry overhaul for the canary lab"
POSTING_PHRASE = "Marmaladelighthouse reconciliation platform canary role"
EMAIL = "zebracanary.student@example.edu"
TOKEN = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJxdWlsbGNhbmFyeSJ9.cXVpbGxjYW5hcnlzaWduYXR1cmU"

# name -> the marker that identifies it in a log line
MARKERS = {
    "resume_phrase": "Zanzibarquokka",
    "posting_phrase": "Marmaladelighthouse",
    "email": "zebracanary",
    "token": "eyJhbGciOiJSUzI1NiJ9",
}


def leaks(*texts):
    """The names of the canaries that appear in any of `texts` (strings or lists of strings)."""
    lines = []
    for text in texts:
        lines.extend([text] if isinstance(text, str) else list(text))
    joined = "\n".join(str(line) for line in lines).lower()
    return sorted(name for name, marker in MARKERS.items() if marker.lower() in joined)


def captured(logs=(), capsys=None, caplog=None):
    """Everything a test captured: the injected logger's lines, stdout and stderr, Python logging."""
    lines = list(logs)
    if capsys is not None:
        out = capsys.readouterr()
        lines += [out.out, out.err]
    if caplog is not None:
        lines += [record.getMessage() for record in caplog.records]
        lines.append(caplog.text)
    return lines
