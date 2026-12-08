"""EB-T06: classify leftover sections with Bedrock, under the budget (EB-003, EB-017, EB-020, EB-024).

Only sections EB-T04 couldn't place are sent, one at a time, with their heading,
their `source`, and the category list, between markers holding a per-call random
value. The header block is never sent. Before every call a worst-case cost is
reserved through JDM-I04 with a new attempt ID. The reply comes from one forced
tool at temperature 0, and every returned heading, bullet, name, and value must be
an exact substring of the section's source: anything else is dropped and counted.

A classified section becomes an ordinary Section; anything that can't be classified
stays a Leftover, which is banked as `unclassified` and never retried (EB-020).
Logs and metrics carry counts, tokens, costs, and the prompt version: never resume text.

The budget object is the JDM-T05 reservation package. This
module codes against JDM-I04 and EB-Q14's answer through two methods:
  estimate_micro_usd(model_id, input_tokens, output_tokens) -> int
      (raises PriceUnknown when the model has no price)
  reserve(sub, attempt_id, upper_bound_micro_usd, now) -> {"status": ..., "nextAttemptAt"?}
"""
import json
import os
import secrets
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from froop_budget import Budget, PriceUnknown
from froop_logging import Logger, emit_metric
from structure import HEADINGS, Entry, ParsedResume, Section, Span

PROMPT_VERSION = "leftover_v1"
PROMPT = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.txt").read_text(encoding="utf-8")
CATEGORIES = tuple(HEADINGS) + ("other",)
TOOL = "record_section"
_EXACT = "Exact text copied from the section"
SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "entries": {"type": "array", "items": {"type": "object", "properties": {
            "heading": {"type": ["string", "null"], "description": _EXACT},
            "bullets": {"type": "array", "items": {"type": "string", "description": _EXACT}}},
            "required": ["bullets"]}},
        "skill_lines": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string", "description": _EXACT},
            "values": {"type": "array", "items": {"type": "string", "description": _EXACT}}},
            "required": ["name", "values"]}},
    },
    "required": ["category", "entries", "skill_lines"],
}
# Which entry shape each category's headed items take, so the Renderer draws them (DEL-001).
_ENTRY_TYPE = {"education": "education", "experience": "role", "leadership": "role"}


@dataclass(frozen=True)
class Settings:
    model_id: str
    max_sections: int = 3  # EB-024
    max_section_chars: int = 6000
    max_output_tokens: int = 1500
    timeout_seconds: float = 20
    # Tokens the provider adds around what we send: message framing and its tool-use instructions.
    request_overhead_tokens: int = 1000  # EB-024 amendment A

    @classmethod
    def from_env(cls):
        env = os.environ.get
        return cls(model_id=os.environ["BEDROCK_MODEL_PARSER_LEFTOVERS"],
                   max_sections=int(env("PARSER_MAX_LEFTOVER_SECTIONS", cls.max_sections)),
                   max_section_chars=int(env("PARSER_MAX_SECTION_CHARS", cls.max_section_chars)),
                   max_output_tokens=int(env("PARSER_MAX_OUTPUT_TOKENS", cls.max_output_tokens)),
                   timeout_seconds=float(env("PARSER_BEDROCK_TIMEOUT_SECONDS", cls.timeout_seconds)),
                   request_overhead_tokens=int(env("PARSER_REQUEST_OVERHEAD_TOKENS", cls.request_overhead_tokens)))


@dataclass
class Outcome:
    resume: ParsedResume
    unclassified_reason: str = None  # None when every leftover was classified


def _emf(name_values):
    """Per-call token, cost, and span counts as Froop/Parser metrics, through froop_logging (OPS-T08).

    EstimatedCostMicroUsd is the reserved upper bound, not the spend, so it is not OPS-T08's
    BedrockSpendMicroUsd: who emits that is OPS-Q15's open question.
    """
    for name, value in name_values.items():
        emit_metric(name, value, namespace="Froop/Parser", unit="Count")


def _now():
    return datetime.now(timezone.utc)


def classify_leftovers(resume, *, sub, bedrock, budget: Budget, settings, clock=_now, token=lambda: secrets.token_hex(8),
                       attempt_id=lambda: str(uuid.uuid4()), log=None, emit_metrics=_emf):
    """Return the resume with classifiable leftovers turned into Sections, and why any weren't.

    `log` is a froop_logging Logger."""
    if not resume.leftovers:
        return Outcome(resume)
    sections, remaining, reason = list(resume.sections), [], None
    log = (log or Logger("parser")).bind(sub=sub, promptVersion=PROMPT_VERSION)
    stop = None  # once the budget says no, nothing else is sent (EB-020)

    def note(event, **fields):
        log.info(event, **fields)

    for index, left in enumerate(resume.leftovers):
        if stop or index >= settings.max_sections or len(left.source.source) > settings.max_section_chars:
            note("leftover_not_sent", index=index,
                 why=stop or ("too_many_sections" if index >= settings.max_sections else "section_too_long"))
            remaining.append(left)
            continue
        marker = f"section-{token()}"
        request = _request(left, marker, settings)
        input_tokens = input_token_bound(_converse_args(request, settings), settings)
        try:
            bound = int(budget.estimate_micro_usd(settings.model_id, input_tokens, settings.max_output_tokens))
        except PriceUnknown:
            stop = reason = "blocked_configuration"
            note("leftover_not_sent", index=index, why=stop)
            remaining.append(left)
            continue
        reservation = budget.reserve(sub, f"parser:{attempt_id()}", bound, clock())
        status = reservation.get("status")
        if status != "reserved":  # already_reserved is never permission to call again (JDM-I04)
            stop = reason = "blocked_configuration" if status == "blocked_configuration" else "classification_deferred"
            note("leftover_not_sent", index=index, why=stop, reservation=status)
            remaining.append(left)
            continue
        section, metrics = _call(bedrock, left, request, settings)
        emit_metrics({"BedrockInputTokens": metrics["inputTokens"], "BedrockOutputTokens": metrics["outputTokens"],
                      "EstimatedCostMicroUsd": bound, "RejectedSpans": metrics["rejected"]})
        note("leftover_classified" if section else "leftover_unclassified", index=index,
             category=section.category if section else None, result=metrics["result"],
             inputTokens=metrics["inputTokens"], outputTokens=metrics["outputTokens"],
             estimatedCostMicroUsd=bound, rejectedSpans=metrics["rejected"])
        if section:
            sections.append(section)
        else:
            remaining.append(left)
    if remaining and reason is None:
        reason = "not_classified"
    sections.sort(key=lambda s: s.heading.start)
    return Outcome(replace(resume, sections=sections, leftovers=remaining), reason)


def _request(left, marker, settings):
    return (f"Allowed categories: {', '.join(CATEGORIES)}\n"
            f"<{marker}>\n{left.heading.source}\n{left.source.source}\n</{marker}>")


def _converse_args(request, settings):
    """The whole Converse request. The call and the reservation both use it, so they can't drift apart."""
    return {"modelId": settings.model_id, "system": [{"text": PROMPT}],
            "messages": [{"role": "user", "content": [{"text": request}]}],
            "inferenceConfig": {"maxTokens": settings.max_output_tokens, "temperature": 0},
            "toolConfig": {"tools": [{"toolSpec": {"name": TOOL, "description": "Record the section's category and items.",
                                                   "inputSchema": {"json": SCHEMA}}}],
                           "toolChoice": {"tool": {"name": TOOL}}}}


def input_token_bound(args, settings):
    """A worst-case input token count for one Converse request (EB-024 amendment A).

    Counts everything the model reads: the system prompt, the message, and the tool
    definition with its JSON schema, serialized as UTF-8 JSON. A byte-level tokenizer
    makes at most one token per byte of text, so the byte count bounds the tokens for any
    model and any script; JSON punctuation only adds margin. The provider's own framing
    and tool-use instructions aren't in the request, so a configured allowance covers them.
    Characters / 3 undercounted short sections, the schema, and non-ASCII text
    (Luke Campbell's PR #28 review).
    """
    read = {key: args[key] for key in ("system", "messages", "toolConfig")}
    return len(json.dumps(read, ensure_ascii=False).encode("utf-8")) + settings.request_overhead_tokens


def _call(bedrock, left, request, settings):
    metrics = {"inputTokens": 0, "outputTokens": 0, "rejected": 0, "result": "ok"}
    try:
        reply = bedrock.converse(**_converse_args(request, settings))
    except Exception as err:  # an error or timeout leaves it unclassified; the reservation stands (EB-017)
        metrics["result"] = f"error:{type(err).__name__}"
        return None, metrics
    usage = reply.get("usage", {})
    metrics.update(inputTokens=int(usage.get("inputTokens", 0)), outputTokens=int(usage.get("outputTokens", 0)))
    answer = next((block["toolUse"].get("input") for block in reply.get("output", {}).get("message", {}).get("content", [])
                   if "toolUse" in block and block["toolUse"].get("name") == TOOL), None)
    if not _matches_schema(answer):
        metrics["result"] = "bad_schema"
        return None, metrics
    section, rejected = _to_section(left, answer)
    metrics["rejected"] = rejected
    if section is None:
        metrics["result"] = "nothing_survived"
    return section, metrics


def _matches_schema(answer):
    if not isinstance(answer, dict) or not isinstance(answer.get("category"), str):
        return False
    entries, lines = answer.get("entries", []), answer.get("skill_lines", [])
    if not isinstance(entries, list) or not isinstance(lines, list):
        return False
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("bullets", []), list):
            return False
        if entry.get("heading") is not None and not isinstance(entry["heading"], str):
            return False
        if not all(isinstance(b, str) for b in entry.get("bullets", [])):
            return False
    for line in lines:
        if not isinstance(line, dict) or not isinstance(line.get("name"), str) or not isinstance(line.get("values"), list):
            return False
        if not all(isinstance(v, str) for v in line["values"]):
            return False
    return True


class _Finder:
    """Locates returned text in the section's source, in order, as exact Spans (EB-003)."""

    def __init__(self, span):
        self.span, self.position, self.rejected = span, 0, 0

    def find(self, text):
        if not isinstance(text, str) or not text.strip():
            return None
        text = text.strip()
        at = self.span.source.find(text, self.position)
        if at < 0:
            at = self.span.source.find(text)  # out of order is fine; invented text isn't
        if at < 0:
            self.rejected += 1
            return None
        self.position = at + len(text)
        return Span(text, self.span.start + at)


def _to_section(left, answer):
    category = answer["category"] if answer["category"] in CATEGORIES else "other"
    finder = _Finder(left.source)
    section = Section(left.heading, category)
    if category == "technical_skills" or (answer.get("skill_lines") and not answer.get("entries")):
        for line in answer.get("skill_lines", []):
            name = finder.find(line["name"])
            values = [v for v in (finder.find(value) for value in line["values"]) if v]
            if name and values:
                section.skill_categories.append((name, values))
    for item in answer.get("entries", []):
        heading = finder.find(item.get("heading")) if item.get("heading") is not None else None
        bullets = [b for b in (finder.find(text) for text in item.get("bullets", [])) if b]
        if heading:
            section.entries.append(Entry(_ENTRY_TYPE.get(category, "project"), {"left": heading}, bullets))
        else:
            section.bullets += bullets
    return (None if section.is_empty() else section), finder.rejected
