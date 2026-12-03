"""WEB-T05: a student's settings, their defaults, and their limits (WEB-008, DB-I05)."""
from .errors import ApiError

DELIVERY_MODES = ("instant", "hourly", "daily")
FILTER_LISTS = ("titleIncludes", "titleExcludes", "locationIncludes")
MAX_TERMS = 20
MAX_TERM_LENGTH = 60


def default_settings() -> dict:
    """What a new student starts with (DB-I05 and its amendment A)."""
    return {
        "deliveryMode": "daily",
        "titleIncludes": ["intern", "junior", "entry", "new grad", "graduate"],
        "titleExcludes": [],
        "locationIncludes": [],
    }


def _invalid(message: str) -> ApiError:
    # Messages name the field and the rule, never the value the client sent.
    return ApiError(400, "invalid_settings", message)


def validate_settings(settings: dict) -> dict:
    """Return the settings as they will be stored (terms trimmed), or raise a 400."""
    if settings["deliveryMode"] not in DELIVERY_MODES:
        raise _invalid("deliveryMode must be instant, hourly, or daily.")
    cleaned = {"deliveryMode": settings["deliveryMode"]}
    for name in FILTER_LISTS:
        terms = [term.strip() for term in settings[name]]
        if len(terms) > MAX_TERMS:
            raise _invalid(f"{name} can hold at most {MAX_TERMS} terms.")
        if any(not term for term in terms):
            raise _invalid(f"{name} can't hold an empty term.")
        if any(len(term) > MAX_TERM_LENGTH for term in terms):
            raise _invalid(f"A term in {name} can be at most {MAX_TERM_LENGTH} characters.")
        if len({term.casefold() for term in terms}) != len(terms):
            raise _invalid(f"{name} repeats a term.")
        cleaned[name] = terms
    return cleaned
