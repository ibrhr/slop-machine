"""Normalize the raw transcript source into the pipeline's sentence list.

The transcript source is either STT segments (faster-whisper output is
already sentence-like, so normalization is deliberately minimal) or subtitle
cues extracted from the container / a user file (one cue = one sentence, with
markup cleaned). Either way the output contract is identical: chronological
order, contiguous indices from 0, non-empty stripped text, timestamps
preserved untouched — they refer to the source video and are later used to
resolve scene timestamps.

If real-world STT output ever proves not sentence-like, a punctuation-based
splitter plugs in here without any pipeline changes.
"""

from __future__ import annotations

import re

from app.models.media import SubtitleStream
from app.models.transcript import Sentence, STTSegment, SubtitleCue


def sentences_from_segments(segments: list[STTSegment]) -> list[Sentence]:
    sentences: list[Sentence] = []
    for seg in sorted(segments, key=lambda s: (s.start, s.end)):
        text = seg.text.strip()
        if not text:
            continue
        sentences.append(Sentence(index=len(sentences), start=seg.start, end=seg.end, text=text))
    return sentences


# ---------------------------------------------------------------- subtitles

_ASS_OVERRIDE_RE = re.compile(r"\{[^}]*\}")
_TAG_RE = re.compile(r"<[^>]+>")
_LEADING_SOUNDS_RE = re.compile(r"^(?:\s*(?:\[[^\]]*\]|\([^)]*\)))+")
_WHITESPACE_RE = re.compile(r"\s+")

# Subtitle codecs that carry text (image-based ones like PGS/VobSub can't be
# converted to SRT and are never transcript sources).
TEXT_SUBTITLE_CODECS = frozenset({"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text"})

# ISO 639-1 -> equivalent stream language tags (ISO 639-2). Extend as needed.
_LANGUAGE_TAGS: dict[str, frozenset[str]] = {"en": frozenset({"en", "eng"})}


def _clean_cue_text(text: str) -> str:
    text = _ASS_OVERRIDE_RE.sub("", text)
    text = _TAG_RE.sub("", text)
    lines = []
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("-"):
            line = line[1:].strip()
        lines.append(line)
    text = " ".join(lines)
    text = _LEADING_SOUNDS_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", text).strip()


def sentences_from_cues(cues: list[SubtitleCue]) -> list[Sentence]:
    """One cue = one sentence, with subtitle markup cleaned away."""
    sentences: list[Sentence] = []
    for cue in sorted(cues, key=lambda c: (c.start, c.end)):
        text = _clean_cue_text(cue.text)
        if not text:
            continue
        sentences.append(Sentence(index=len(sentences), start=cue.start, end=cue.end, text=text))
    return sentences


def pick_subtitle_stream(streams: list[SubtitleStream], language: str) -> SubtitleStream | None:
    """Pick the embedded text stream to transcribe from, if any.

    Candidates must carry text (not bitmaps) and be tagged with the configured
    language. A non-SDH track is preferred over an SDH one, then the lowest
    stream index wins.
    """
    tags = _LANGUAGE_TAGS.get(language.lower(), frozenset({language.lower()}))
    candidates = [
        s
        for s in streams
        if s.codec.lower() in TEXT_SUBTITLE_CODECS and (s.language or "").lower() in tags
    ]

    def is_sdh(stream: SubtitleStream) -> bool:
        title = (stream.title or "").lower()
        return "sdh" in title or "hearing" in title

    candidates.sort(key=lambda s: (is_sdh(s), s.index))
    return candidates[0] if candidates else None
