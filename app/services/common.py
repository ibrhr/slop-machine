"""Shared helpers for LLM-backed services."""

from __future__ import annotations

import json
from collections.abc import Callable

from app.errors import ValidationError
from app.logging import get_logger
from app.providers.base import LLMProvider, LLMResponseSchema

logger = get_logger("llm")

_RETRY_INSTRUCTION = (
    "\n\nYour previous response was invalid: {error}\n"
    "Respond with ONLY the corrected JSON object, no other text."
)


def extract_json_object(raw: str) -> dict:
    """Extract and parse the first JSON object in an LLM response.

    Tolerates markdown fences and surrounding prose by slicing from the
    first ``{`` to the last ``}``.
    """
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValidationError(f"no JSON object found in response: {text[:200]!r}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as e:
        raise ValidationError(f"invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ValidationError(f"expected a JSON object, got {type(data).__name__}")
    return data


def llm_json_call[T](
    llm: LLMProvider,
    *,
    system: str,
    user: str,
    parse: Callable[[str], T],
    stage_name: str,
    response_schema: LLMResponseSchema,
) -> T:
    """Call the LLM and parse/validate the response, with exactly one
    corrective retry on validation failure."""
    raw = llm.complete(system=system, user=user, response_schema=response_schema)
    try:
        return parse(raw)
    except ValidationError as e:
        logger.warning("%s: invalid LLM response (%s); retrying once", stage_name, e)
        retry_user = user + _RETRY_INSTRUCTION.format(error=e)
        raw_retry = llm.complete(
            system=system,
            user=retry_user,
            response_schema=response_schema,
        )
        return parse(raw_retry)
