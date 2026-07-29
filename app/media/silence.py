"""Parse ffmpeg ``silencedetect`` filter output into SilenceInterval lists."""

from __future__ import annotations

import re

from app.models.media import SilenceInterval

_SILENCE_START_RE = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(-?[\d.]+)\s*\|\s*silence_duration:\s*(-?[\d.]+)")

_MERGE_EPSILON_S = 0.05


def parse_silencedetect(
    stderr: str, *, total_duration: float | None = None
) -> list[SilenceInterval]:
    """Parse silencedetect log output.

    Handles an unterminated trailing silence (``silence_start`` with no
    matching ``silence_end``) by extending it to ``total_duration`` when
    known. Clamps to [0, total_duration] and merges adjacent/overlapping
    intervals.
    """
    intervals: list[SilenceInterval] = []
    pending_start: float | None = None

    for line in stderr.splitlines():
        if m := _SILENCE_START_RE.search(line):
            pending_start = float(m.group(1))
        elif m := _SILENCE_END_RE.search(line):
            end = float(m.group(1))
            if pending_start is not None:
                intervals.append(SilenceInterval(start=pending_start, end=end))
                pending_start = None

    if pending_start is not None and total_duration is not None:
        intervals.append(SilenceInterval(start=pending_start, end=total_duration))

    clamped = []
    for iv in intervals:
        start = max(0.0, iv.start)
        end = iv.end if total_duration is None else min(iv.end, total_duration)
        if end - start > 0:
            clamped.append(SilenceInterval(start=round(start, 3), end=round(end, 3)))

    clamped.sort(key=lambda iv: iv.start)
    merged: list[SilenceInterval] = []
    for iv in clamped:
        if merged and iv.start <= merged[-1].end + _MERGE_EPSILON_S:
            merged[-1] = SilenceInterval(start=merged[-1].start, end=max(merged[-1].end, iv.end))
        else:
            merged.append(iv)
    return merged
