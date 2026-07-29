"""Build short-form caption events from word-level timings of the FINAL video.

The final video is transcribed fresh (it contains TTS commentary and
reordered scenes), so captions always match the rendered audio. Words are
grouped into caption events of a few words; a new event starts on sentence
punctuation, a long pause, or when a word/duration limit is reached.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.config import SubtitlesSettings
from app.errors import SubtitlesError
from app.models.transcript import STTSegment, WordTiming

_SENTENCE_ENDERS = (".", "!", "?")


@dataclass
class CaptionEvent:
    start: float
    end: float
    words: list[WordTiming]


def words_from_segments(
    segments: list[STTSegment], *, require_word_timings: bool
) -> tuple[list[WordTiming], str | None]:
    """Collect a flat, sorted word list from STT segments.

    Segments without word timings get their text distributed evenly across
    their duration (logged fallback ``even_distribution``); if
    ``require_word_timings`` is set, that raises SubtitlesError instead.
    """
    words: list[WordTiming] = []
    used_fallback = False

    for seg in segments:
        if seg.words:
            words.extend(seg.words)
            continue
        tokens = seg.text.split()
        if not tokens:
            continue
        if require_word_timings:
            raise SubtitlesError(
                "STT provider returned no word-level timestamps for the final video "
                "and subtitles.require_word_timings is set"
            )
        used_fallback = True
        duration = max(seg.end - seg.start, 0.01)
        per_word = duration / len(tokens)
        for i, token in enumerate(tokens):
            words.append(
                WordTiming(
                    start=round(seg.start + i * per_word, 3),
                    end=round(seg.start + (i + 1) * per_word, 3),
                    text=token,
                )
            )

    words.sort(key=lambda w: (w.start, w.end))
    return words, ("even_distribution" if used_fallback else None)


def replace_known_narration(
    words: list[WordTiming], narrations: list[tuple[float, float, str]]
) -> list[WordTiming]:
    """Swap STT's transcription of our own narration for the text we wrote.

    STT hears the TTS like any other audio and mishears it ("Morty" -> "morning"),
    but the narration text is known exactly, and so is the window it plays in
    (``AssemblyPlan.narration_spans``). Words overlapping a narration window are
    dropped and replaced by the real line, spread evenly across the window —
    the same approximation used for segments that arrive without word timings.
    """
    kept = [
        w for w in words if not any(w.start < end and w.end > start for start, end, _ in narrations)
    ]
    for start, end, text in narrations:
        tokens = text.split()
        if not tokens:
            continue
        per_word = max(end - start, 0.01) / len(tokens)
        kept.extend(
            WordTiming(
                start=round(start + i * per_word, 3),
                end=round(start + (i + 1) * per_word, 3),
                text=token,
            )
            for i, token in enumerate(tokens)
        )
    kept.sort(key=lambda w: (w.start, w.end))
    return kept


def build_caption_events(
    words: list[WordTiming],
    cfg: SubtitlesSettings,
    *,
    breaks: Sequence[float] = (),
) -> list[CaptionEvent]:
    """Group words into caption events per the configured break rules.

    ``breaks`` are times a caption must never span — the edges of each
    narration. Without them the last chopped-off word of the muted dialogue
    gets glued onto the narration's opening caption ("I So Morty ...").
    """
    if not words:
        return []

    groups: list[list[WordTiming]] = []
    current: list[WordTiming] = []

    for word in words:
        if current:
            gap = word.start - current[-1].end
            would_duration = word.end - current[0].start
            if (
                len(current) >= cfg.max_words_per_caption
                or gap > cfg.word_gap_s
                or would_duration > cfg.max_caption_s
                or current[-1].text.endswith(_SENTENCE_ENDERS)
                or any(current[-1].start < b <= word.start for b in breaks)
            ):
                groups.append(current)
                current = []
        current.append(word)
    if current:
        groups.append(current)

    events: list[CaptionEvent] = []
    for i, group in enumerate(groups):
        start = group[0].start
        end = group[-1].end + cfg.tail_pad_s
        if i + 1 < len(groups):
            end = min(end, groups[i + 1][0].start)
        end = max(end, start + 0.01)
        events.append(CaptionEvent(start=round(start, 3), end=round(end, 3), words=group))
    return events
