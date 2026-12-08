"""JDM-I03 serialized render request validation."""
import json

MAX_RENDER_PAYLOAD_BYTES = 200 * 1024
_REQUIRED_KEYS = frozenset({
    "schemaVersion",
    "sub",
    "postingKey",
    "docId",
    "requestId",
    "generation",
    "reason",
    "rankedExperiences",
    "rankedProjects",
    "skills",
})
_ALLOWED_KEYS = _REQUIRED_KEYS | {"rankedSectionBullets"}
_VALID_REASONS = frozenset({"new_match", "regenerate"})


class InvalidRenderPayload(ValueError):
    def __init__(self, error_code, message):
        super().__init__(message)
        self.error_code = error_code


class RenderPayloadTooLarge(InvalidRenderPayload):
    pass


def validate_render_payload(
    raw_payload,
    *,
    sub=None,
    posting_key=None,
    doc_id=None,
    request_id=None,
    generation=None,
):
    """Validate serialized JDM-I03 JSON bytes (<= 200 KiB) without mutating or re-encoding."""
    if not isinstance(raw_payload, str) or not raw_payload:
        raise InvalidRenderPayload("invalid_render_payload", "Stored renderPayload must be a non-empty JSON string")
    byte_len = len(raw_payload.encode("utf-8"))
    if byte_len > MAX_RENDER_PAYLOAD_BYTES:
        raise RenderPayloadTooLarge(
            "render_payload_too_large",
            f"renderPayload is {byte_len} bytes, over the {MAX_RENDER_PAYLOAD_BYTES}-byte limit",
        )
    try:
        parsed = json.loads(raw_payload)
    except ValueError as exc:
        raise InvalidRenderPayload("invalid_render_payload", "Stored renderPayload is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload must be a JSON object")

    keys = set(parsed)
    missing = _REQUIRED_KEYS - keys
    extra = keys - _ALLOWED_KEYS
    if missing or extra:
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload keys do not match JDM-I03")

    if type(parsed["schemaVersion"]) is not int or parsed["schemaVersion"] != 1:
        raise InvalidRenderPayload("invalid_render_payload", "Unsupported JDM-I03 schemaVersion")
    if parsed["reason"] not in _VALID_REASONS:
        raise InvalidRenderPayload("invalid_render_payload", "Unsupported JDM-I03 render reason")
    if type(parsed["generation"]) is not int or parsed["generation"] < 1:
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload generation must be a positive integer")

    for str_field in ("sub", "postingKey", "docId", "requestId"):
        if not isinstance(parsed[str_field], str) or not parsed[str_field]:
            raise InvalidRenderPayload("invalid_render_payload", f"renderPayload {str_field} must be non-empty")
    for list_field in ("rankedExperiences", "rankedProjects", "skills"):
        if not isinstance(parsed[list_field], list):
            raise InvalidRenderPayload("invalid_render_payload", f"renderPayload {list_field} must be a list")
    if "rankedSectionBullets" in parsed and not isinstance(parsed["rankedSectionBullets"], list):
        raise InvalidRenderPayload("invalid_render_payload", "renderPayload rankedSectionBullets must be a list")

    expected = {
        "sub": sub,
        "postingKey": posting_key,
        "docId": doc_id,
        "requestId": request_id,
        "generation": generation,
    }
    for field, want in expected.items():
        if want is not None and parsed[field] != want:
            raise InvalidRenderPayload("invalid_render_payload", f"renderPayload {field} does not match Work record")
    return parsed
