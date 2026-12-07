# Renderer contract fixtures (DEL-I01)

DEL-I01 is the resume PDF key layout: `resume/{sub}/{postingKey}/g{generation}.pdf`. One file per generation, never overwritten (DEL-009).

- `del_i01_keys.json`: sample `(sub, postingKey, generation) -> key` cases, plus `malformedKeys` that must be rejected.
- `del_i01.py`: a pure-Python validator, `build_key(sub, posting_key, generation)` and `parse_key(key) -> (sub, posting_key, generation)`. It imports nothing from the Renderer.

**Provider:** the Renderer (DEL-T04, Ryan Fusco). A test in `services/renderer/test_del_i01_contract.py` fails if `handler.pdf_key` drifts from this fixture.

**Consumers:** the API (WEB-T04, WEB-007), which signs PDF URLs and lists `earlierResumes`. Load the fixture and validator in your tests instead of hard-coding the layout.
