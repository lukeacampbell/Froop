"""DEL-T01 criterion 5: compile a sample inside the Lambda runtime and time it.

A measurement harness only, not the Renderer handler (DEL-T04). It uses the
hardened compile from compile.py (DEL-T02).
"""
import time

from compile import CompileFailed, compile_pdf
from experience_bank import sample_files

_STARTED = time.monotonic()  # module import time, for the cold start


def _timed(tex):
    started = time.monotonic()
    try:
        result = compile_pdf(tex, unchecked_for_measurement=True)
        return {"ok": True, "seconds": round(time.monotonic() - started, 2), "pages": result.pages, "log": ""}
    except CompileFailed as err:
        return {"ok": False, "seconds": round(time.monotonic() - started, 2), "pages": None,
                "reason": err.reason, "log": err.log[-1500:]}


def handler(event, context):
    sample = event.get("sample", "clean")
    tex = event.get("tex") or sample_files.read(sample).decode("utf-8")
    return {"sample": sample, "first": _timed(tex), "second": _timed(tex),
            "sinceImport": round(time.monotonic() - _STARTED, 2)}
