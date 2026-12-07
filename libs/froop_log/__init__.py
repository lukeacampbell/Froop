"""OPS-T08: JSON logs and EMF metrics for every Froop Lambda (OPS-I04).

    from froop_log import Logger
    log = Logger("scraper").for_request(context.aws_request_id)
    log.info("posting_seen", sourceId=source_id, postingKey=key)
    log.metric("PostingsFound", 3, sourceId=source_id)

Every line is one JSON object with `service`, `environment`, `requestId`, and the IDs that
trace one posting from scrape to email (`sourceId`, `postingKey`, `sub`, `docId`).

What is never written (root AGENTS.md, OPS-I04, WEB-005):
- fields whose name says token, secret, password, authorization, cookie, email, resume, text,
  latex, description, prompt, body, or content
- any value that looks like an email address, a JWT, or a bearer token
- free text: any string longer than MAX_VALUE_CHARS, and any nested list or object

The environment comes from `environment=` or the FROOP_ENV variable; the metrics namespace
from `namespace=` or FROOP_METRICS_NAMESPACE (default "Froop", which the ops module's
dashboard and alarms read).
"""
import json
import os
import re
import sys
import time

# Criterion 2: the metrics OPS-I04 names, with their CloudWatch units. Bedrock spend is the
# estimated cost of one call in US dollars; the dashboard and alarms sum it per hour and per day.
METRICS = {
    "PostingsFound": "Count",
    "Matches": "Count",
    "PdfsRendered": "Count",
    "EmailsSent": "Count",
    "BedrockSpendUSD": "None",
    "DeferredWork": "Count",
    "InvalidRankingOutput": "Count",
}
DEFAULT_NAMESPACE = "Froop"
MAX_VALUE_CHARS = 200

_SENSITIVE_KEY = re.compile(
    r"token|secret|passw|authoriz|cookie|e-?mail|resume|text|latex|description|prompt|body|content",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_JWT = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
_BEARER = re.compile(r"\bbearer\s+\S+", re.IGNORECASE)
_RESERVED = {"service", "environment", "requestId", "level", "event", "timestamp", "_aws"}


_DROP = object()


def _safe(key, value):
    """Return the value to log, or _DROP to leave the field out."""
    if key in _RESERVED or _SENSITIVE_KEY.search(key):
        return _DROP
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if not isinstance(value, str) or len(value) > MAX_VALUE_CHARS:
        return _DROP
    if _EMAIL.search(value) or _JWT.search(value) or _BEARER.search(value):
        return _DROP
    return value


def clean(fields):
    """Keep only the fields that are safe to log."""
    kept = {str(key): _safe(str(key), value) for key, value in fields.items()}
    return {key: value for key, value in kept.items() if value is not _DROP}


class Logger:
    def __init__(self, service, environment=None, request_id=None, namespace=None, stream=None, clock=time.time):
        self.service = service
        self.environment = environment or os.environ.get("FROOP_ENV")
        self.request_id = request_id
        self.namespace = namespace or os.environ.get("FROOP_METRICS_NAMESPACE") or DEFAULT_NAMESPACE
        self._stream = stream
        self._clock = clock

    def for_request(self, request_id):
        """The same logger, stamped with one invocation's request ID."""
        return Logger(self.service, self.environment, request_id, self.namespace, self._stream, self._clock)

    def _base(self):
        return {"service": self.service, "environment": self.environment, "requestId": self.request_id}

    def _write(self, record):
        print(json.dumps(record, separators=(",", ":")), file=self._stream or sys.stdout, flush=True)

    def log(self, level, event, /, **fields):
        self._write({"level": level, "event": event, **self._base(), **clean(fields)})

    def info(self, event, /, **fields):
        self.log("INFO", event, **fields)

    def warning(self, event, /, **fields):
        self.log("WARNING", event, **fields)

    def error(self, event, /, **fields):
        self.log("ERROR", event, **fields)

    def metric(self, name, value, /, **fields):
        """Write one EMF record. No dimensions, so every service's values add up in one series."""
        if name not in METRICS:
            raise ValueError(f"unknown metric {name!r}; add it to froop_log.METRICS (OPS-I04)")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("a metric value is a number")
        self._write({
            "_aws": {
                "Timestamp": int(self._clock() * 1000),
                "CloudWatchMetrics": [{
                    "Namespace": self.namespace,
                    "Dimensions": [[]],
                    "Metrics": [{"Name": name, "Unit": METRICS[name]}],
                }],
            },
            name: value,
            **self._base(),
            **clean(fields),
        })
