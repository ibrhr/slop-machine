"""Test doubles for the inference provider protocols.

Used in tests so the pipeline runs deterministically without inference
dependencies, network, or GPU. Chosen explicitly via
``ProviderSettings(name="mock", ...)`` in test code, never wired through
``config.toml``.
"""

from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

from app.errors import ProviderError
from app.models.transcript import STTSegment
from app.providers.base import LLMResponseSchema, TTSResult


class MockSTT:
    """Returns a fixed list of STT segments for any audio.

    Options:
      - ``segments``: inline list of {"start", "end", "text", "words"?}
      - ``segments_file``: path to a JSON file with the same list
    """

    def __init__(self, segments: list[STTSegment]) -> None:
        self._segments = segments
        self.calls: list[Path] = []

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> MockSTT:
        raw: Any = options.get("segments")
        if raw is None and (file := options.get("segments_file")):
            raw = json.loads(Path(file).read_text(encoding="utf-8"))
        if raw is None:
            raise ProviderError(
                "MockSTT requires 'segments' or 'segments_file' in provider options"
            )
        # An explicit "index" in the data wins; otherwise assign sequentially.
        return cls([STTSegment.model_validate({"index": i, **u}) for i, u in enumerate(raw)])

    def transcribe(self, audio: Path, *, language: str) -> list[STTSegment]:
        self.calls.append(audio)
        return list(self._segments)


class MockLLM:
    """Returns canned responses in call order.

    Options:
      - ``responses``: inline list of strings
      - ``response_files``: list of paths to text files, one response each

    Queueing an invalid response first is how retry paths are tested.
    """

    def __init__(self, responses: list[str]) -> None:
        if not responses:
            raise ProviderError("MockLLM requires at least one response")
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> MockLLM:
        responses: list[str] = list(options.get("responses") or [])
        for file in options.get("response_files") or []:
            responses.append(Path(file).read_text(encoding="utf-8"))
        return cls(responses)

    def complete(
        self,
        *,
        system: str,
        user: str,
        response_schema: LLMResponseSchema | None = None,
    ) -> str:
        self.calls.append({"system": system, "user": user, "response_schema": response_schema})
        if not self._responses:
            raise ProviderError("MockLLM ran out of canned responses")
        return self._responses.pop(0)


class MockTTS:
    """Synthesizes a sine-tone WAV whose duration derives from word count.

    Options: ``seconds_per_word``, ``min_duration_s`` — see ``__init__``.
    """

    def __init__(self, *, seconds_per_word: float = 0.35, min_duration_s: float = 0.4) -> None:
        self.seconds_per_word = seconds_per_word
        self.min_duration_s = min_duration_s
        self.calls: list[str] = []

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> MockTTS:
        known = {"seconds_per_word", "min_duration_s"}
        if unknown := set(options) - known:
            raise ProviderError(
                f"MockTTS: unknown option(s) {sorted(unknown)}; known: {sorted(known)}"
            )
        return cls(**{key: float(value) for key, value in options.items()})

    def synthesize(self, text: str, *, voice: str, out_path: Path) -> TTSResult:
        self.calls.append(text)
        words = max(1, len(text.split()))
        duration = max(self.min_duration_s, words * self.seconds_per_word)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        _write_sine_wav(out_path, duration_s=duration)
        return TTSResult(path=out_path, duration_s=duration)


def _write_sine_wav(
    path: Path, *, duration_s: float, sample_rate: int = 16000, freq: float = 220.0
) -> None:
    n_frames = int(sample_rate * duration_s)
    frames = bytearray()
    for i in range(n_frames):
        value = int(0.3 * 32767 * math.sin(2 * math.pi * freq * i / sample_rate))
        frames += struct.pack("<h", value)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))
