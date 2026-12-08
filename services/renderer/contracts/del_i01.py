"""DEL-I01 validator: the resume PDF key layout `resume/{sub}/{postingKey}/g{generation}.pdf`.

Pure Python with no imports from the Renderer, so any folder can load it. The character
sets match the key builders in `libs/froop_keys` (sub: letters, digits, `-`; posting key:
letters, digits, `.`, `_`, `-`).
"""
import re

_SUB = r"[A-Za-z0-9-]{1,128}"
_POSTING_KEY = r"[A-Za-z0-9._-]{1,200}"
_KEY = re.compile(rf"resume/({_SUB})/({_POSTING_KEY})/g([1-9][0-9]*)\.pdf")


def build_key(sub, posting_key, generation):
    """The S3 key of one generation's PDF. Raises ValueError on a bad part."""
    if not isinstance(sub, str) or not re.fullmatch(_SUB, sub):
        raise ValueError(f"Invalid sub: {sub!r}")
    if not isinstance(posting_key, str) or not re.fullmatch(_POSTING_KEY, posting_key):
        raise ValueError(f"Invalid posting key: {posting_key!r}")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
        raise ValueError(f"Invalid generation: {generation!r}")
    return f"resume/{sub}/{posting_key}/g{generation}.pdf"


def parse_key(key):
    """Return `(sub, posting_key, generation)`. Raises ValueError on a malformed key."""
    match = _KEY.fullmatch(key) if isinstance(key, str) else None
    if not match:
        raise ValueError(f"Invalid resume PDF key: {key!r}")
    return match.group(1), match.group(2), int(match.group(3))
