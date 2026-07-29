"""faster-whisper STT provider.

faster-whisper's transcribe() yields sentence-like segments with start/end
timestamps; those segments are used directly as the transcript's sentences.
Word timestamps are always requested (needed for subtitles on the final
video). English-only deployments should use the ``distil-large-v3`` model.

The faster_whisper package is imported lazily inside __init__ so the rest
of the app (and the test suite) runs without inference packages installed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.device import INSTALL_HINT
from app.errors import ProviderError
from app.models.transcript import STTSegment, WordTiming


class FasterWhisperSTT:
    """Options (all optional):
    - ``model``: faster-whisper model name, or path to a local model directory.
      The distilled models are English-only; "turbo" is multilingual
      large-v3-turbo. See scripts/download_models.py.
    - ``device``: "cuda" | "cpu" (default "cuda")
    - ``compute_type``: "int8" on CPU, "float16" on GPU, ...
    - ``beam_size``: beam-search width
    - ``vad_filter``: skip silence via VAD
    """

    def __init__(
        self,
        *,
        model: str = "distil-large-v3",
        device: str = "cuda",
        compute_type: str = "int8",
        beam_size: int = 5,
        vad_filter: bool = True,
    ) -> None:
        try:
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise ProviderError(INSTALL_HINT) from e
        self._model = WhisperModel(model, device=device, compute_type=compute_type)
        self._beam_size = beam_size
        self._vad_filter = vad_filter

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> FasterWhisperSTT:
        try:
            return cls(**options)
        except TypeError as e:
            raise ProviderError(f"invalid faster_whisper provider options: {e}") from e

    def transcribe(self, audio: Path, *, language: str) -> list[STTSegment]:
        segments, _info = self._model.transcribe(
            str(audio),
            language=language,
            beam_size=self._beam_size,
            vad_filter=self._vad_filter,
            word_timestamps=True,
        )
        out: list[STTSegment] = []
        for seg in segments:
            words = [WordTiming(start=w.start, end=w.end, text=w.word) for w in (seg.words or [])]
            out.append(
                STTSegment(
                    index=len(out),
                    start=float(seg.start),
                    end=float(seg.end),
                    text=seg.text.strip(),
                    words=words or None,
                )
            )
        return out
