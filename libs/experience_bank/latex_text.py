"""EB-023: the rules that turn an item's LaTeX `source` into plain `text`.

Applied to every header, heading, field, bullet, and skill. Every rule only
deletes markup or swaps an escape for its character; none adds, removes, or
reorders a word the student wrote. The rules live here, in the package, so the
parser and any other reader agree (EB-023).

Escaped braces (`\\{`, `\\}`) and `\\textbackslash` keep their character: rule 9
removes only grouping braces written in the source (proposed answer to EB-Q15).
"""
import re

from .templates import allowed_commands

_COMMANDS = allowed_commands()
_FORMATTING = set(_COMMANDS["formatting"])
_LAYOUT = set(_COMMANDS["layout"])
_LAYOUT_WITH_LENGTH = {"vspace", "hspace"}
_ESCAPES = {"&": "&", "%": "%", "$": "$", "#": "#", "_": "_", "{": "{", "}": "}"}
_MATH_SYMBOLS = _COMMANDS["math"]
_STRUCTURE = {"begin", "end"}
_PUNCTUATION = [("---", "—"), ("--", "–"), ("``", '"'), ("''", '"'), ("~", " ")]


def to_text(source):
    """Plain text for one item's `source`, by EB-023 rules 1 to 9, in order."""
    return " ".join(_Renderer(strip_comments(source)).render(math=False).split())


def strip_comments(source):
    """Rule 1: an unescaped % and the rest of its line are removed (EB-023, amendment A).

    The one place that decides which `%` starts a comment (EB-T09 criterion 4): `text`
    uses it, and so does the Renderer's sanitizer (DEL-T02), so the two can't drift.
    The parser's structure scan uses the same rule through `comment_ranges` (EB-T10).

    A `%` inside the first `{...}` argument of `\\href` or `\\url` isn't a comment:
    hyperref reads a top-level link address with `%` as an ordinary character, so that
    argument is copied as written. A `%` anywhere else still starts one, including in an
    `\\href` label, after a link, and before a link (which comments the link out).
    """
    out, at = [], 0
    for start, end in comment_ranges(source):
        out.append(source[at:start])
        at = end
    out.append(source[at:])
    return "".join(out)


def comment_ranges(source):
    """Where rule 1 finds comments: a `(start, end)` pair for each, as offsets into `source`.

    `start` is the `%` that starts the comment, and `end` is its line break (which isn't
    part of the comment) or the end of `source`. `strip_comments` removes exactly these
    ranges, and the parser's structure scan (EB-T10) skips exactly these, so the two
    can't disagree on which `%` starts a comment.
    """
    ranges, i, ends = [], 0, None
    while i < len(source):
        ch = source[i]
        if ch == "\\":
            link = _LINK.match(source, i)
            if not link:
                i += 2
                continue
            # An unclosed address is ordinary text (EB-T12): scan on right after its `{`.
            if ends is None:
                ends = _group_ends(source)  # one linear pass for every group in `source`
            end = ends.get(link.end() - 1)
            i = link.end() if end is None else end
        elif ch == "%":
            newline = source.find("\n", i)
            end = len(source) if newline < 0 else newline
            ranges.append((i, end))
            i = end
        else:
            i += 1
    return ranges


_LINK = re.compile(r"\\(?:href|url)(?![A-Za-z])\s*\{")


def _group_ends(source):
    """For every `{` that is closed, the index just after its `}`, found in one pass (linear time).

    An unclosed `{` has no entry. A backslash and the character after it are skipped, as in TeX.
    """
    ends, stack, i = {}, [], 0
    while i < len(source):
        ch = source[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            ends[stack.pop()] = i + 1
        i += 1
    return ends


class _Renderer:
    def __init__(self, source):
        self.s, self.i = source, 0

    def render(self, math, stop=None):
        """Render until the end, or until the unescaped character `stop`."""
        out, run = [], []

        def flush():
            if run:
                out.append(_punctuate("".join(run)))
                run.clear()

        while self.i < len(self.s):
            ch = self.s[self.i]
            if stop and ch == stop:
                self.i += 1
                break
            if ch == "\\":
                flush()
                out.append(self._command(math))
            elif ch == "{":
                flush()
                self.i += 1
                out.append(self.render(math, stop="}"))  # rule 9: grouping braces go
            elif ch == "}":
                self.i += 1  # an unmatched closing brace is leftover markup
            elif ch == "$" and not math:
                flush()
                self.i += 1
                out.append(self.render(math=True, stop="$"))  # rule 7
            else:
                run.append(ch)
                self.i += 1
        flush()
        return "".join(out)

    # --- Commands ---------------------------------------------------------------------------

    def _command(self, math):
        self.i += 1  # the backslash
        if self.i >= len(self.s):
            return ""
        ch = self.s[self.i]
        if not ch.isalpha():
            self.i += 1
            if ch == "\\":  # rule 4: \\ is a line break, removed with any [length]
                self._skip_optional()
                return " "
            if ch in _ESCAPES:  # rule 5
                return _ESCAPES[ch]
            return " " if ch.isspace() else ""
        name = self._name()
        if name == "textbackslash":  # rule 5
            self._skip_empty_group()
            return "\\"
        if name in _STRUCTURE:  # rule 1: \begin{env} and \end{env} go with the name
            self._read_group()
            if name == "begin":
                self._skip_optional()
            return " "
        if name == "item":  # rule 1
            self._skip_optional()
            return " "
        if name == "href":  # rule 2: the label
            self._read_group()
            return self._render_group(math)
        if name == "url":  # rule 2: the address, as written
            group = self._read_group()
            return group or ""
        if math and name in _MATH_SYMBOLS:  # rule 7
            return _MATH_SYMBOLS[name]
        if name in _LAYOUT:  # rule 4, with any length argument
            self._skip_star()
            if name in _LAYOUT_WITH_LENGTH:
                self._read_group()
            return " "
        if name in _FORMATTING:  # rule 3: keep the argument
            return self._render_group(math) if self._at_group() else " "
        if math:  # rule 7: any other command inside math is removed
            return ""
        # Rule 8: any other command keeps its arguments' text, separated by a space.
        args = []
        while self._at_group():
            args.append(self._render_group(math))
        return " " + " ".join(args) + " " if args else " "

    def _name(self):
        start = self.i
        while self.i < len(self.s) and self.s[self.i].isalpha():
            self.i += 1
        return self.s[start:self.i]

    def _skip_spaces(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n":
            self.i += 1

    def _at_group(self):
        j = self.i
        while j < len(self.s) and self.s[j] in " \t\r\n":
            j += 1
        return j < len(self.s) and self.s[j] == "{"

    def _render_group(self, math):
        self._skip_spaces()
        self.i += 1  # the opening brace
        return self.render(math, stop="}")

    def _read_group(self):
        """The raw text of the next {...} group, or None if there isn't one."""
        if not self._at_group():
            return None
        self._skip_spaces()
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

    def _skip_optional(self):
        j = self.i
        while j < len(self.s) and self.s[j] in " \t":
            j += 1
        if j < len(self.s) and self.s[j] == "[":
            end = self.s.find("]", j)
            self.i = len(self.s) if end < 0 else end + 1

    def _skip_star(self):
        if self.i < len(self.s) and self.s[self.i] == "*":
            self.i += 1

    def _skip_empty_group(self):
        if self.s.startswith("{}", self.i):
            self.i += 2


def _punctuate(run):
    """Rule 6, applied only to characters written in the source."""
    for written, replacement in _PUNCTUATION:
        run = run.replace(written, replacement)
    return run


def is_blank(source):
    """True if the source has no text left once markup is removed."""
    return not re.search(r"\w", to_text(source))
