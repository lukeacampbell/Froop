"""DEL-T02 criterion 1: reduce every item's `source` to LaTeX the Renderer allows.

Allowed: the macros the Froop template defines (supported_templates(), DEL-001),
the commands allowed_commands() returns (EB-023 rules 3 to 7, DEL-023), links
(DEL-002), and the environments the header and lists use. Any other macro is
reduced to its text arguments (DEL-002), so the words stay the same and only
formatting can be lost. Comments are dropped, stray special characters are
escaped, and unbalanced braces are repaired, so one item can't break the page.
"""
import re

from experience_bank import allowed_commands, supported_templates

_COMMANDS = allowed_commands()
TEMPLATE_MACROS = {name for t in supported_templates()["templates"] for name in t["macros"]}
TEXT_COMMANDS = set(_COMMANDS["formatting"]) | set(_COMMANDS["layout"]) | {"textbackslash", "href", "url", "item"}
MATH_COMMANDS = set(_COMMANDS["math"])
ALLOWED = TEMPLATE_MACROS | TEXT_COMMANDS | MATH_COMMANDS | {"begin", "end"}
ENVIRONMENTS = {"center", "itemize", "enumerate"}
_ESCAPABLE = set(_COMMANDS["escapes"]) - {"textbackslash"}  # & % $ # _ { }
_BARE_SPECIALS = {"#": "\\#", "&": "\\&"}


def sanitize_source(source):
    """The item's LaTeX with every disallowed command reduced to its text arguments."""
    return _Sanitizer(_strip_comments_keeping_links(source)).run()


_LINK = re.compile(r"\\(?:href|url)(?![A-Za-z])\s*\{")


def _strip_comments_keeping_links(source):
    """`strip_comments`, except that a `\\href` or `\\url` address is copied as written.

    In LaTeX, hyperref reads a top-level link's address with `%` as an ordinary
    character, so `\\url{https://example.com/a%20b}` isn't a comment. Stripping first
    cut the address at the `%` and lost the rest of the line, including an `\\href`'s
    label (Luke Campbell's second PR #22 review). `_plain_url` then escapes the `%`.
    """
    out, i = [], 0
    while i < len(source):
        ch = source[i]
        if ch == "\\":
            link = _LINK.match(source, i)
            if link:
                end = _group_end(source, link.end() - 1)
                out.append(source[i:end])
                i = end
                continue
            out.append(source[i:i + 2])
            i += 2
        elif ch == "%":
            newline = source.find("\n", i)
            i = len(source) if newline < 0 else newline
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _group_end(source, start):
    """The index just after the `{...}` group that opens at `start` (the end if unclosed)."""
    depth, i = 0, start
    while i < len(source):
        ch = source[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(source)


class _Sanitizer:
    def __init__(self, source):
        self.s, self.i, self.math, self.depth = source, 0, False, 0

    def run(self):
        out = self._until(stop_at_close=False)
        if self.math:
            out += "$"
        return out + "}" * self.depth

    def _until(self, stop_at_close):
        out = []
        while self.i < len(self.s):
            ch = self.s[self.i]
            if ch == "\\":
                out.append(self._command())
            elif ch == "{":
                self.i += 1
                self.depth += 1
                inner = self._until(stop_at_close=True)
                out.append("{" + inner + "}")
            elif ch == "}":
                self.i += 1
                if stop_at_close:
                    self.depth -= 1
                    return "".join(out)
                # an unmatched closing brace is dropped
            elif ch == "$":
                self.i += 1
                self.math = not self.math
                out.append("$")
            elif ch in _BARE_SPECIALS:
                self.i += 1
                out.append(_BARE_SPECIALS[ch])
            elif ch == "_" and not self.math:
                self.i += 1
                out.append("\\_")
            elif ch == "^" and not self.math:
                self.i += 1
                out.append("\\textasciicircum{}")
            elif ch == "^" and self.s.startswith("^^", self.i):
                # TeX reads ^^5c as a backslash, which could smuggle in a command (DEL-024).
                self.i += 1
                out.append("^{}")
            else:
                out.append(ch)
                self.i += 1
        if stop_at_close:
            self.depth -= 1  # the group closes at the end; run() won't add a brace for it
        return "".join(out)

    def _command(self):
        start = self.i
        self.i += 1
        if self.i >= len(self.s):
            return ""
        ch = self.s[self.i]
        if not ch.isalpha():
            self.i += 1
            if ch == "\\":
                return "\\\\" + self._optional()
            if ch in _ESCAPABLE or ch == " ":
                return "\\" + ch
            return ""  # accents and other control symbols are dropped
        while self.i < len(self.s) and self.s[self.i].isalpha():
            self.i += 1
        name = self.s[start + 1:self.i]
        if name in ("begin", "end"):
            env = self._raw_group()
            if env in ENVIRONMENTS:
                return f"\\{name}{{{env}}}" + (self._optional() if name == "begin" else "")
            if name == "begin":
                self._optional()
            return " "
        if name == "href":
            url = _plain_url(self._raw_group())
            return f"\\href{{{url}}}" + (self._group() if self._at_group() else "{}")
        if name == "url":
            return f"\\url{{{_plain_url(self._raw_group())}}}"
        if name in MATH_COMMANDS and not self.math:
            return self._reduce()
        if name in ALLOWED:
            return "\\" + name
        return self._reduce()

    def _reduce(self):
        """Rule 8 / DEL-002: an unknown command keeps only its arguments' text."""
        args = []
        while self._at_group():
            args.append(self._group())
        return " " + " ".join(args) + " "

    def _at_group(self):
        j = self.i
        while j < len(self.s) and self.s[j] in " \t\r\n":
            j += 1
        return j < len(self.s) and self.s[j] == "{"

    def _group(self):
        while self.s[self.i] in " \t\r\n":
            self.i += 1
        self.i += 1
        self.depth += 1
        return "{" + self._until(stop_at_close=True) + "}"

    def _raw_group(self):
        if not self._at_group():
            return ""
        while self.s[self.i] in " \t\r\n":
            self.i += 1
        depth, start = 0, self.i + 1
        while self.i < len(self.s):
            ch = self.s[self.i]
            if ch == "\\":
                self.i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return self.s[start:self.i - 1]
            self.i += 1
        return self.s[start:]

    def _optional(self):
        if self.i < len(self.s) and self.s[self.i] == "[":
            end = self.s.find("]", self.i)
            if end > 0:
                text = self.s[self.i:end + 1]
                self.i = end + 1
                if "\\" not in text and "{" not in text.replace("{}", ""):
                    return text
        return ""


def _plain_url(url):
    """A link target with no commands or braces in it, pointing where the student's did.

    `%` and `#` are kept, escaped as `\\%` and `\\#`: hyperref turns them back into the
    same characters in the link and in `\\url`'s visible text, even inside another
    command's argument. Deleting them changed where a link went (Luke Campbell's PR #22
    review). A student's own `\\#` or `\\%` comes out the same way.
    """
    kept = "".join(ch for ch in url if ch not in "\\{}")
    return kept.replace("%", "\\%").replace("#", "\\#")


def sanitize_resume(resume):
    """A copy of a get_bank-shaped resume with every `source` sanitized."""
    if isinstance(resume, dict):
        return {k: (sanitize_source(v) if k == "source" else sanitize_resume(v)) for k, v in resume.items()}
    if isinstance(resume, list):
        return [sanitize_resume(v) for v in resume]
    return resume
