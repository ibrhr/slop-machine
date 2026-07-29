"""Shared test data and markers.

This module contains reusable values, not pytest fixtures. Test modules import
from here instead of importing ``conftest.py`` directly.
"""

from __future__ import annotations

import json
import shutil

import pytest

from app.models.transcript import STTSegment, WordTiming

SILENCE_WINDOWS = [(8.0, 12.0), (20.0, 24.0), (30.0, 34.0)]
VIDEO_DURATION_S = 40.0

ffmpeg_missing = shutil.which("ffmpeg") is None
requires_ffmpeg = pytest.mark.skipif(ffmpeg_missing, reason="ffmpeg not available")


def make_segment(index: int, start: float, end: float, sentence: str) -> STTSegment:
    tokens = sentence.split()
    per_word = (end - start) / len(tokens)
    words = [
        WordTiming(
            start=round(start + i * per_word, 3),
            end=round(start + (i + 1) * per_word, 3),
            text=token,
        )
        for i, token in enumerate(tokens)
    ]
    return STTSegment(index=index, start=start, end=end, text=sentence, words=words)


# Timed to avoid the synthetic video's silence windows (speech over the tone).
SENTENCE_DATA = [
    (1.0, 3.0, "The door swings open."),
    (3.4, 5.4, "Nobody expected this."),
    (13.0, 15.0, "He reads the letter."),
    (15.4, 17.4, "Everything changes now."),
    (25.0, 27.0, "We leave right now."),
    (27.4, 29.4, "The engine roars loudly."),
]

MOCK_SEGMENTS: list[STTSegment] = [
    make_segment(i, start, end, text) for i, (start, end, text) in enumerate(SENTENCE_DATA)
]

SELECTION_RESPONSE = json.dumps(
    {
        "summary": "A visitor arrives, a letter changes everything, and the group "
        "flees into the night.",
        "scenes": [
            {"start": 0, "end": 1, "reason": "Cold open that sets the tone.", "importance": 8},
            {"start": 2, "end": 3, "reason": "The pivotal discovery.", "importance": 10},
            {"start": 4, "end": 5, "reason": "Urgent escape with a strong hook.", "importance": 7},
        ],
    }
)

COMMENTARY_RESPONSE = json.dumps(
    {
        "commentaries": [
            {"after_scene": 0, "text": "Tonight, everything changes for them."},
            {"after_scene": 2, "text": "But nothing could prepare them for this."},
        ]
    }
)


def _srt_timestamp(t: float) -> str:
    ms = round(t * 1000)
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _make_srt(cues: list[tuple[float, float, str]]) -> str:
    return "".join(
        f"{i}\n{_srt_timestamp(start)} --> {_srt_timestamp(end)}\n{text}\n\n"
        for i, (start, end, text) in enumerate(cues, start=1)
    )


# Mirrors MOCK_SEGMENTS so a subtitles-sourced run produces the same sentences.
EPISODE_SRT = _make_srt(SENTENCE_DATA)

# Same timings as EPISODE_SRT, distinctive texts: proves which source was used.
DISTINCTIVE_SRT = _make_srt(
    [
        (start, end, f"File cue {word}.")
        for (start, end, _), word in zip(
            SENTENCE_DATA, ("one", "two", "three", "four", "five", "six"), strict=True
        )
    ]
)

# Cues that cleaning drops entirely (sound descriptions only).
JUNK_SRT = _make_srt([(1.0, 3.0, "[MUSIC PLAYING]"), (4.0, 6.0, "(APPLAUSE)")])
