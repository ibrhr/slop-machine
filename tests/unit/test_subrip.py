"""SRT parsing: real-world .srt text becomes typed cues (start/end/text).

Spec: tolerant of what ffmpeg and release groups actually emit — the numeric
counter line is optional, CRLF/BOM are tolerated, positioning metadata after
the timestamps is ignored, malformed blocks are skipped, and non-SRT input
yields no cues (the caller decides whether that is an error).
"""

import pytest

from app.media.subrip import parse_srt


def test_parses_a_standard_block():
    (cue,) = parse_srt("1\n00:00:01,000 --> 00:00:03,500\nHello there.\n")
    assert cue.start == pytest.approx(1.0)
    assert cue.end == pytest.approx(3.5)
    assert cue.text == "Hello there."


def test_timestamps_beyond_one_hour():
    (cue,) = parse_srt("7\n01:23:45,678 --> 01:23:47,000\nlate cue.\n")
    assert cue.start == pytest.approx(5025.678, abs=1e-3)
    assert cue.end == pytest.approx(5027.0, abs=1e-3)


def test_multiline_cue_text_is_kept():
    (cue,) = parse_srt("1\n00:00:01,000 --> 00:00:02,000\nline one\nline two\n")
    assert cue.text == "line one\nline two"


def test_counter_line_is_optional():
    (cue,) = parse_srt("00:00:01,000 --> 00:00:02,000\nno counter.\n")
    assert cue.text == "no counter."


def test_crlf_and_bom_are_tolerated():
    (cue,) = parse_srt("\ufeff1\r\n00:00:01,000 --> 00:00:02,000\r\nwindows file.\r\n")
    assert cue.text == "windows file."


def test_positioning_metadata_after_timestamps_is_ignored():
    (cue,) = parse_srt("1\n00:00:01,000 --> 00:00:02,000 X1:10 X2:20\npositioned.\n")
    assert cue.text == "positioned."


def test_malformed_blocks_are_skipped():
    text = (
        "1\n00:00:01,000 --> 00:00:02,000\ngood one.\n\n"
        "this block has no timestamps\n\n"
        "2\n00:00:03,000 --> 00:00:04,000\ngood two.\n"
    )
    assert [c.text for c in parse_srt(text)] == ["good one.", "good two."]


def test_non_srt_text_yields_no_cues():
    assert parse_srt("this is not a subtitle file at all") == []
