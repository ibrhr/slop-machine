"""OpenAI-compatible LLM provider.

Works with any endpoint speaking the OpenAI chat-completions API (OpenAI,
DeepSeek, vLLM, OpenRouter, ...). Connection settings come from provider
options or environment variables — options win over env:

  ``model``    options.model    or SLOP_LLM_MODEL      (required)
  ``api_key``  options.api_key  or SLOP_LLM_API_KEY    (required)
  ``base_url`` options.base_url or SLOP_LLM_BASE_URL   (optional; SDK default)

Optional knobs: ``temperature`` (omitted unless set), ``timeout_s`` (120),
``max_retries`` (2, handled by the SDK), and ``structured_output_mode``
(``json_schema`` by default; ``json_object`` for compatibility endpoints).

When a response schema is supplied, it is sent as a strict, named
``json_schema`` response format. Compatibility endpoints that only implement
the older JSON mode can opt into ``json_object``; in that mode the schema is
included in the user message because the API cannot enforce it. The pipeline
validates every payload itself regardless.

The openai package is imported lazily so the rest of the app (and the test
suite) runs without inference packages installed.
"""

from __future__ import annotations

import json
import os
from typing import Any

from app.device import INSTALL_HINT
from app.errors import ProviderError
from app.providers.base import LLMResponseSchema

ENV_BASE_URL = "SLOP_LLM_BASE_URL"
ENV_API_KEY = "SLOP_LLM_API_KEY"
ENV_MODEL = "SLOP_LLM_MODEL"


class OpenAILLM:
    def __init__(
        self,
        *,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        timeout_s: float = 120.0,
        max_retries: int = 2,
        structured_output_mode: str = "json_schema",
    ) -> None:
        model = model or os.environ.get(ENV_MODEL)
        api_key = api_key or os.environ.get(ENV_API_KEY)
        base_url = base_url or os.environ.get(ENV_BASE_URL)
        if not model:
            raise ProviderError(
                f"LLM model not configured: set {ENV_MODEL} or providers.llm options.model"
            )
        if not api_key:
            raise ProviderError(
                f"LLM API key not configured: set {ENV_API_KEY} or providers.llm options.api_key"
            )
        if structured_output_mode not in {"json_schema", "json_object"}:
            raise ProviderError(
                "invalid structured_output_mode; expected 'json_schema' or 'json_object'"
            )
        try:
            from openai import OpenAI
        except ImportError as e:
            raise ProviderError(INSTALL_HINT) from e

        client_kwargs: dict[str, Any] = {
            "api_key": api_key,
            "timeout": timeout_s,
            "max_retries": max_retries,
        }
        if base_url:
            client_kwargs["base_url"] = base_url
        self._client = OpenAI(**client_kwargs)
        self._model = model
        self._temperature = temperature
        self._structured_output_mode = structured_output_mode

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> OpenAILLM:
        try:
            return cls(**options)
        except TypeError as e:
            raise ProviderError(f"invalid openai llm provider options: {e}") from e

    def complete(
        self,
        *,
        system: str,
        user: str,
        response_schema: LLMResponseSchema | None = None,
    ) -> str:
        # Safe to import here: the client could only have been built with the
        # package installed.
        from openai import OpenAIError

        if response_schema is not None and self._structured_output_mode == "json_object":
            user = (
                f"{user}\n\nReturn a JSON object matching this schema exactly:\n"
                f"{json.dumps(response_schema.schema, separators=(',', ':'))}"
            )

        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self._temperature is not None:
            kwargs["temperature"] = self._temperature
        if response_schema is not None:
            if self._structured_output_mode == "json_schema":
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": response_schema.name,
                        "strict": True,
                        "schema": response_schema.schema,
                    },
                }
            else:
                kwargs["response_format"] = {"type": "json_object"}

        try:
            response = self._client.chat.completions.create(**kwargs)
        except OpenAIError as e:
            raise ProviderError(f"LLM request failed: {e}") from e

        if not response.choices:
            raise ProviderError("LLM returned no choices")
        choice = response.choices[0]
        if choice.finish_reason == "length":
            raise ProviderError("LLM response was truncated before completion")
        if choice.finish_reason == "content_filter":
            raise ProviderError("LLM response was interrupted by the content filter")
        refusal = getattr(choice.message, "refusal", None)
        if refusal:
            raise ProviderError(f"LLM refused the request: {refusal}")
        content = choice.message.content
        if not content:
            raise ProviderError("LLM returned an empty response")
        return content
