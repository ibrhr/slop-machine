"""Fish Audio TTS provider (API-based, no local inference).

Uses the Fish Audio REST API at POST /v1/tts. Pure stdlib HTTP — no
inference packages or third-party HTTP libraries needed. The provider is
imported lazily by the registry only when configured as ``fish_audio``.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any

from app.errors import ProviderError
from app.providers.base import TTSResult

ENV_API_KEY = "SLOP_FISH_API_KEY"
ENV_MODEL = "SLOP_FISH_MODEL"
ENV_REFERENCE_ID = "SLOP_FISH_REFERENCE_ID"

DEFAULT_MODEL = "s2.1-pro-free"
DEFAULT_BASE_URL = "https://api.fish.audio"


class FishAudioTTS:
    """Options (all optional except ``api_key`` when no env var set):

    - ``api_key``: Fish Audio API key (env ``SLOP_FISH_API_KEY``)
    - ``model``: model name (default ``"s2.1-pro-free"``)
    - ``reference_id``: voice model ID from the Fish Audio library (omit for
      the default voice)
    - ``base_url``: API base URL (default ``"https://api.fish.audio"``)
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = DEFAULT_MODEL,
        reference_id: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
    ) -> None:
        self._api_key = api_key or os.environ.get(ENV_API_KEY)
        if not self._api_key:
            raise ProviderError(
                f"Fish Audio API key not configured: set {ENV_API_KEY} "
                "or providers.tts options.api_key"
            )
        self._model = model or os.environ.get(ENV_MODEL) or DEFAULT_MODEL
        self._reference_id = reference_id or os.environ.get(ENV_REFERENCE_ID)
        self._base_url = base_url

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> FishAudioTTS:
        try:
            return cls(**options)
        except TypeError as e:
            raise ProviderError(f"invalid fish_audio provider options: {e}") from e

    def synthesize(self, text: str, *, voice: str, out_path: Path) -> TTSResult:
        _ = voice
        payload: dict[str, Any] = {"text": text, "format": "wav"}
        if self._reference_id:
            payload["reference_id"] = self._reference_id

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}/v1/tts",
            data=data,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "model": self._model,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                audio_bytes = resp.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")[:500]
            raise ProviderError(f"Fish Audio API HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise ProviderError(f"Fish Audio API request failed: {e.reason}") from e
        except OSError as e:
            raise ProviderError(f"Fish Audio API request failed: {e}") from e

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(audio_bytes)
        try:
            with wave.open(str(out_path), "rb") as wav:
                rate = wav.getframerate()
                bytes_per_frame = wav.getnchannels() * wav.getsampwidth()
                audio_bytes_read = 0
                while chunk := wav.readframes(64 * 1024):
                    audio_bytes_read += len(chunk)
                if rate <= 0 or bytes_per_frame <= 0 or audio_bytes_read % bytes_per_frame:
                    raise wave.Error("invalid PCM frame layout")
                duration_s = (audio_bytes_read // bytes_per_frame) / rate
        except (wave.Error, EOFError, OSError) as e:
            raise ProviderError(f"Fish Audio returned invalid WAV: {e}") from e

        return TTSResult(path=out_path, duration_s=round(duration_s, 3))
