"""The supported templates (EB-015) and the EB-023 command lists (EB-I03).

The parser uses both to read uploads (EB-T04). Delivery defines every macro in
supported_templates() in its template (DEL-001) and allows exactly
allowed_commands() in the Renderer (DEL-023). Adding a template is one change here.
"""
from copy import deepcopy

# Always supported, whatever the template (EB-015).
_STRUCTURE = {
    "sections": ["section", "section*"],
    "lists": ["itemize", "enumerate"],
    "item": "item",
}

# Jake's Resume macros and their argument counts (EB-015, amended 2026-11-24; EB-016).
_TEMPLATES = [
    {
        "id": "jakes-resume",
        "name": "Jake's Resume",
        "macros": {
            "resumeSubheading": 4,
            "resumeSubSubheading": 2,
            "resumeProjectHeading": 2,
            "resumeItem": 1,
            "resumeSubItem": 1,
            "resumeSubHeadingListStart": 0,
            "resumeSubHeadingListEnd": 0,
            "resumeItemListStart": 0,
            "resumeItemListEnd": 0,
        },
    },
]

# EB-023 rules 3 to 7.
_COMMANDS = {
    "formatting": ["textbf", "textit", "emph", "underline", "texttt", "textsc", "small", "large", "mbox", "resumeItem"],
    "layout": ["vspace", "hspace", "hfill", "vfill", "smallskip", "medskip", "bigskip", "newline", "\\",
               "centering", "scshape", "bfseries", "itshape", "Huge", "huge", "LARGE", "Large"],
    "escapes": {"&": "&", "%": "%", "$": "$", "#": "#", "_": "_", "{": "{", "}": "}", "textbackslash": "\\"},
    "punctuation": {"~": " ", "---": "\u2014", "--": "\u2013", "``": "\"", "''": "\""},
    "math": {"sim": "~", "cdot": "\u00b7", "bullet": "\u2022"},
}


def supported_templates():
    """{"structure": always-supported commands, "templates": [{id, name, macros: {name: argCount}}]}."""
    return {"structure": deepcopy(_STRUCTURE), "templates": deepcopy(_TEMPLATES)}


def allowed_commands():
    """EB-023 rules 3 to 7: formatting and layout commands, escapes, punctuation, and math symbols."""
    return deepcopy(_COMMANDS)
