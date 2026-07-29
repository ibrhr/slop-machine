"""Provider protocols: the seams where real STT/LLM/TTS plug in (iteration 2).

Iteration 1 ships only deterministic mock implementations; the pipeline is
fully exercised through these interfaces.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.models.transcript import STTSegment


@dataclass(frozen=True)
class LLMResponseSchema:
    """Named JSON Schema for a model response."""

    name: str
    schema: dict[str, Any]


class STTProvider(Protocol):
    """Speech-to-text. Returns segments (sentence-like units). Implementations
    should populate ``STTSegment.words`` (word-level timestamps) when
    available — required for quality subtitles on the final video."""

    def transcribe(self, audio: Path, *, language: str) -> list[STTSegment]: ...


class LLMProvider(Protocol):
    """Text generation with distinct instruction and input messages."""

    def complete(
        self,
        *,
        system: str,
        user: str,
        response_schema: LLMResponseSchema | None = None,
    ) -> str: ...


@dataclass
class TTSResult:
    path: Path
    duration_s: float


class TTSProvider(Protocol):
    """Text-to-speech. Must report the true audio duration."""

    def synthesize(self, text: str, *, voice: str, out_path: Path) -> TTSResult: ...
