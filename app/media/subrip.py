"""Parse SubRip (.srt) text into typed cues.

Tolerant of what ffmpeg and release groups actually emit: the numeric counter
line is optional, CRLF/BOM are handled, positioning metadata after the
timestamps is ignored, and malformed blocks are skipped. Cue text is kept
as-is (multiline, markup included) — cleaning happens in
``app.services.sentences``.
"""

from __future__ import annotations

import re

from app.models.transcript import SubtitleCue

_TIMESTAMP_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
)


def _to_seconds(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_srt(text: str) -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    normalized = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n\s*\n", normalized):
        lines = [line for line in block.strip().split("\n") if line.strip()]
        if not lines:
            continue
        # The timestamp line is the first line, or the second when a numeric
        # counter line precedes it.
        ts_line = 0 if _TIMESTAMP_RE.search(lines[0]) else 1
        if ts_line >= len(lines) or not (match := _TIMESTAMP_RE.search(lines[ts_line])):
            continue
        body = "\n".join(lines[ts_line + 1 :])
        if not body.strip():
            continue
        cues.append(
            SubtitleCue(
                start=_to_seconds(*match.group(1, 2, 3, 4)),
                end=_to_seconds(*match.group(5, 6, 7, 8)),
                text=body,
            )
        )
    return cues
