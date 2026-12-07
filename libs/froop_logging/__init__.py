"""OPS-T08 (OPS-I04): JSON logs and EMF metrics for every Froop Lambda.

Logs::

    from froop_logging import Logger

    log = Logger("parser").for_request(context)   # service, environment, requestId
    log = log.bind(sub=owner, docId=doc_id)       # correlation keys travel with the logger
    log.info("bank_parsed", sections=4)
    log.error("parse_failed", exc=err)            # error type and file:line only, never its message

Every line is one JSON object on stdout, which Lambda sends to CloudWatch Logs. Fields that
could hold a token, an email address, resume text, a job description, or a prompt are dropped
by name, and every string left is scrubbed of email addresses and tokens and cut to a short
length, so a mistake in a caller doesn't leak them (root AGENTS.md, "Never log").

Metrics::

    from froop_logging import emit_metric

    emit_metric("PdfsRendered", 1)
    emit_metric("BedrockSpendMicroUsd", cost, dimensions={"Caller": "matcher"})

The standard metrics (METRICS) have a fixed namespace and unit, and are always published
without dimensions too, so the dashboard and alarms (infra/modules/ops) can name them exactly.
"""

import json
import math
import os
import re
import sys
import time
import traceback

__all__ = ["Logger", "METRICS", "emit_metric", "emf_line", "scrub", "environment_name"]

# --- Redaction ---------------------------------------------------------------------------

# Field names are compared lower-case with "_", "-", and "." removed.
_DROPPED_NAMES = frozenset({
    # tokens and credentials
    "token", "idtoken", "accesstoken", "refreshtoken", "authorization", "auth", "cookie",
    "setcookie", "password", "secret", "apikey", "signature", "credentials", "jwt",
    "xamzsecuritytoken", "sessiontoken", "privatekey", "signingkey",
    # email addresses
    "email", "emailaddress", "emails", "to", "cc", "bcc", "from", "recipient", "recipients",
    "sender", "replyto", "destination", "username",
    # resume text
    "resume", "resumetext", "text", "tex", "latex", "source", "body", "content", "bullet",
    "bullets", "line", "lines", "entry", "entries", "bank", "span", "spans", "raw",
    # job descriptions
    "description", "jobdescription", "posting", "postingbody", "jobbody", "html", "summary",
    # prompts and model output
    "prompt", "prompts", "system", "messages", "messagebody", "input", "output", "completion",
    "modelinput", "modeloutput", "response", "request", "payload", "event",
})
_DROPPED_SUFFIXES = ("token", "password", "secret", "email", "text", "prompt", "description", "body")

_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
_SIGNED_QUERY = re.compile(r"(?i)([?&](?:X-Amz-Signature|X-Amz-Security-Token|X-Amz-Credential|Signature|Key-Pair-Id|Policy)=)[^&\s\"']+")

MAX_STRING = 200  # any string value longer than this is cut; resume and job text is longer
MAX_DEPTH = 4
MAX_ITEMS = 20


def _normal(name):
    return re.sub(r"[_\-.\s]", "", str(name)).lower()


def _dropped(name):
    key = _normal(name)
    return key in _DROPPED_NAMES or key.endswith(_DROPPED_SUFFIXES)


def scrub(value):
    """Remove email addresses, tokens, and signed-URL secrets from a string, and cut it short."""
    text = _EMAIL.sub("[email]", value)
    text = _JWT.sub("[token]", text)
    text = _BEARER.sub(r"\1 [token]", text)
    text = _SIGNED_QUERY.sub(r"\1[redacted]", text)
    if len(text) > MAX_STRING:
        text = text[:MAX_STRING] + "...[cut]"
    return text


def _clean(value, depth=0):
    if isinstance(value, float) and not math.isfinite(value):
        return f"[{value}]"  # NaN and infinity are not valid JSON
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub(value)
    if depth >= MAX_DEPTH:
        return "[nested]"
    if isinstance(value, dict):
        return {str(k): _clean(v, depth + 1) for k, v in list(value.items())[:MAX_ITEMS] if not _dropped(k)}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(v, depth + 1) for v in list(value)[:MAX_ITEMS]]
    # Anything else (bytes, objects) is never written: its repr could hold anything.
    return f"[{type(value).__name__}]"


# --- Logs --------------------------------------------------------------------------------

def environment_name(environ=None):
    """FROOP_ENVIRONMENT if set; otherwise from the function name (froop-<env>-<function>)."""
    environ = os.environ if environ is None else environ
    if environ.get("FROOP_ENVIRONMENT"):
        return environ["FROOP_ENVIRONMENT"]
    parts = environ.get("AWS_LAMBDA_FUNCTION_NAME", "").split("-")
    if len(parts) >= 3 and parts[0] == "froop":
        return parts[1]
    return "local"


# OPS-I04's correlation keys, in the spelling the interface uses.
CORRELATION_KEYS = ("sourceId", "postingKey", "sub", "docId")
_RESERVED = frozenset({"timestamp", "level", "service", "environment", "requestId", "message"})


class Logger:
    """Writes one JSON object per call. Immutable: bind() and for_request() return a new one."""

    def __init__(self, service, *, environment=None, out=None, clock=time.time, _fields=None):
        self.service = service
        self.environment = environment or environment_name()
        self._out = out or (lambda line: print(line, file=sys.stdout, flush=True))
        self._clock = clock
        self._fields = dict(_fields or {})

    def bind(self, **fields):
        """A logger that adds these fields (for example sub, docId, sourceId) to every line."""
        merged = {**self._fields, **fields}
        return Logger(self.service, environment=self.environment, out=self._out, clock=self._clock, _fields=merged)

    def for_request(self, context=None, request_id=None):
        """Bind the Lambda request ID, from the context object or given directly."""
        rid = request_id or getattr(context, "aws_request_id", None)
        return self.bind(requestId=rid) if rid else self

    def debug(self, message, **fields):
        self._write("DEBUG", message, fields)

    def info(self, message, **fields):
        self._write("INFO", message, fields)

    def warning(self, message, **fields):
        self._write("WARNING", message, fields)

    def error(self, message, *, exc=None, **fields):
        self._write("ERROR", message, fields, exc)

    def exception(self, message, **fields):
        """Call inside an except block; logs the current exception like error(exc=...)."""
        self._write("ERROR", message, fields, sys.exc_info()[1])

    def _write(self, level, message, fields, exc=None):
        line = {
            "timestamp": round(self._clock(), 3),
            "level": level,
            "service": self.service,
            "environment": self.environment,
            "message": scrub(str(message)),
        }
        extra = {**self._fields, **fields}
        dropped = 0
        for name, value in extra.items():
            if name in _RESERVED and name != "requestId":
                name = f"field_{name}"
            if _dropped(name):
                dropped += 1
                continue
            line[name] = _clean(value)
        if dropped:
            line["droppedFields"] = dropped  # a count only: the names could say too much
        if exc is not None:
            # The type only. An exception's message can quote resume text, so it is never logged.
            line["errorType"] = type(exc).__name__
            # Where it failed, never the frames' text or locals.
            frames = traceback.extract_tb(exc.__traceback__)[-5:]
            line["errorAt"] = [f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in frames]
        self._out(json.dumps(line, default=str, separators=(",", ":")))


# --- EMF metrics -------------------------------------------------------------------------

# OPS-T08 criterion 2 and OPS-I04: name -> (namespace, unit). The dashboard and alarms in
# infra/modules/ops read these exact names; tests keep the two in step.
METRICS = {
    "PostingsFound": ("Froop/Discovery", "Count"),
    "Matches": ("Froop/Matcher", "Count"),
    "PdfsRendered": ("Froop/Delivery", "Count"),
    "EmailsSent": ("Froop/Delivery", "Count"),
    "BedrockSpendMicroUsd": ("Froop/Bedrock", "None"),
    "DeferredWork": ("Froop/Bedrock", "Count"),
    "InvalidRankingOutput": ("Froop/Matcher", "Count"),
}

_UNITS = frozenset({"Seconds", "Microseconds", "Milliseconds", "Bytes", "Kilobytes", "Megabytes", "Count",
                    "Percent", "Count/Second", "None"})
_DIMENSION_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def emf_line(name, value, *, namespace=None, unit=None, dimensions=None, timestamp_ms=None):
    """One CloudWatch Embedded Metric Format line, as a dict.

    A standard metric takes its namespace and unit from METRICS. Any other metric needs both.
    The metric is published once without dimensions and, when dimensions are given, once more
    with them. Dimension values are scrubbed like log fields and may not be dropped-field names or identity keys (sub, postingKey, docId, sourceId): a dimension
    is a small fixed set such as Caller, because each distinct value is a billed metric.
    """
    if name in METRICS:
        std_namespace, std_unit = METRICS[name]
        if namespace not in (None, std_namespace) or unit not in (None, std_unit):
            raise ValueError(f"{name} is a standard metric in {std_namespace} with unit {std_unit}")
        namespace, unit = std_namespace, std_unit
    if not namespace or not namespace.startswith("Froop/"):
        raise ValueError("custom metrics need a Froop/ namespace")
    unit = unit or "Count"
    if unit not in _UNITS:
        raise ValueError(f"unknown unit {unit}")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("a metric value is a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("a metric value must be finite")
    dimensions = dict(dimensions or {})
    if len(dimensions) > 9:
        raise ValueError("EMF allows nine dimensions")
    for key, dim_value in dimensions.items():
        if not _DIMENSION_NAME.match(key) or _dropped(key) or key == name or key in CORRELATION_KEYS:
            raise ValueError(f"bad dimension name {key!r}")
        if not isinstance(dim_value, str) or not dim_value:
            raise ValueError(f"dimension {key} needs a non-empty string value")
    dimension_sets = [[]] + ([sorted(dimensions)] if dimensions else [])
    line = {
        "_aws": {
            "Timestamp": int(time.time() * 1000) if timestamp_ms is None else int(timestamp_ms),
            "CloudWatchMetrics": [{
                "Namespace": namespace,
                "Dimensions": dimension_sets,
                "Metrics": [{"Name": name, "Unit": unit}],
            }],
        },
        name: value,
    }
    line.update({key: scrub(v)[:250] for key, v in dimensions.items()})
    return line


def emit_metric(name, value, *, namespace=None, unit=None, dimensions=None, out=None):
    """Write one EMF line to stdout (or `out`), which CloudWatch turns into a metric."""
    line = json.dumps(emf_line(name, value, namespace=namespace, unit=unit, dimensions=dimensions),
                      separators=(",", ":"))
    (out or (lambda text: print(text, file=sys.stdout, flush=True)))(line)
