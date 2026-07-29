"""Transcript models: raw STT segments and the normalized sentence list."""

from __future__ import annotations

from pydantic import BaseModel


class WordTiming(BaseModel):
    """A single word with timestamps, as returned by word-level STT."""

    start: float
    end: float
    text: str


class STTSegment(BaseModel):
    """One segment exactly as returned by the STT provider.

    faster-whisper segments are sentence-like units. ``words`` is populated
    only when the provider supports word-level timestamps (needed for
    subtitles on the final video).
    """

    index: int
    start: float
    end: float
    text: str
    words: list[WordTiming] | None = None


class Sentence(BaseModel):
    """The pipeline's transcript unit: one STT segment, normalized.

    Indices are contiguous (0..n-1); ``start``/``end`` are timestamps in the
    source video. The LLM sees only the index and text — never the timestamps.
    """

    index: int
    start: float
    end: float
    text: str

    @property
    def duration(self) -> float:
        return self.end - self.start


class SubtitleCue(BaseModel):
    """One raw cue parsed from an SRT file (embedded or user-provided).

    ``text`` is the cue body as-is (possibly multiline, with markup);
    cleaning happens when cues are normalized into sentences.
    """

    start: float
    end: float
    text: str
