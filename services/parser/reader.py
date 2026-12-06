"""EB-T03: read an uploaded resume safely, before any parsing.

The upload is only ever treated as UTF-8 text (EB-009): nothing here, or
anywhere in the parser, runs latex, pdflatex, or any other program. The file is
split at \\begin{document}; the preamble is ignored, never checked, parsed, or
stored (EB-026). The body is rejected if it holds a dangerous command.

Which `%` hides a \\begin{document} is decided by the shared EB-023 rule 1
(experience_bank.latex_text.comment_ranges, the rule behind strip_comments and the
structure scan), so the reader, the scan, and `text` can't disagree: a `%` in a
`\\href` or `\\url` address isn't a comment (EB-023 amendment A, EB-T11). The
dangerous-command check doesn't skip comments: a command in one still counts.
"""
import os
import re
import time
from bisect import bisect_right
from dataclasses import dataclass

from experience_bank.latex_text import comment_ranges

MAX_UPLOAD_BYTES = 1024 * 1024  # EB-018
DEFAULT_TIME_LIMIT_SECONDS = 10.0  # EB-T03 criterion 4, a setting
DANGEROUS_COMMANDS = ("write18", "input", "include", "openin", "openout", "read", "catcode", "csname")

# A command name ends at the first non-letter, so \include doesn't match \includegraphics.
_DANGEROUS = re.compile(r"\\(" + "|".join(DANGEROUS_COMMANDS) + r")(?![A-Za-z])")
_BEGIN_DOCUMENT = re.compile(r"\\begin\s*\{document\}")


class UploadRejected(Exception):
    """The upload is `failed`. `reason` is too_large, not_utf8, dangerous_command, or timeout."""

    def __init__(self, reason, command=None):
        self.reason, self.command = reason, command
        super().__init__(reason if command is None else f"{reason}: {command}")


class Deadline:
    """The shared time limit for reading and deterministic parsing (EB-T03 criterion 4).

    Parsing code calls `check()` as it goes; past the limit it raises
    UploadRejected("timeout"). Bedrock calls have their own limit (EB-024).
    """

    def __init__(self, seconds=DEFAULT_TIME_LIMIT_SECONDS, clock=time.monotonic):
        self.clock, self.expires = clock, clock() + seconds

    @classmethod
    def from_env(cls):
        return cls(float(os.environ.get("PARSER_TIME_LIMIT_SECONDS", DEFAULT_TIME_LIMIT_SECONDS)))

    def check(self):
        if self.clock() > self.expires:
            raise UploadRejected("timeout")


@dataclass(frozen=True)
class Upload:
    """A decoded upload. `text` is the whole file; `body` starts at `body_offset` in it."""
    text: str
    body: str
    body_offset: int
    has_document_environment: bool


def read_upload(data, deadline=None, max_bytes=MAX_UPLOAD_BYTES):
    """Decode, split, and check an upload. Raises UploadRejected; returns an Upload."""
    deadline = deadline or Deadline()
    if len(data) > max_bytes:
        raise UploadRejected("too_large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise UploadRejected("not_utf8") from None
    deadline.check()
    offset = _document_start(text)
    body = text[offset:] if offset is not None else text
    command = _first_dangerous_command(body)
    if command:
        raise UploadRejected("dangerous_command", command)
    deadline.check()
    return Upload(text, body, offset or 0, offset is not None)


def _is_escaped(text, index):
    """True if the character at `index` follows an odd number of backslashes."""
    count = 0
    while index - count - 1 >= 0 and text[index - count - 1] == "\\":
        count += 1
    return count % 2 == 1


def _document_start(text):
    """Where the first \\begin{document} outside a comment starts, or None.

    The comments are found once per upload, and only if the file has a candidate.
    """
    starts = ends = None
    for match in _BEGIN_DOCUMENT.finditer(text):
        index = match.start()
        if _is_escaped(text, index):
            continue
        if starts is None:
            ranges = comment_ranges(text)
            starts, ends = [start for start, _ in ranges], [end for _, end in ranges]
        k = bisect_right(starts, index) - 1
        if k < 0 or index >= ends[k]:
            return index
    return None


def _first_dangerous_command(body):
    """The first dangerous command in the body, as written (for example `\\input`), or None.

    Commands inside comments count too: the check is deliberately strict. A `\\\\`
    line break followed by a word (`\\\\input`) isn't a command and doesn't count.
    """
    for match in _DANGEROUS.finditer(body):
        if not _is_escaped(body, match.start()):
            return "\\" + match.group(1)
    return None
