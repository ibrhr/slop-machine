"""Transcript source precedence across media probing and pipeline transcription."""

from __future__ import annotations

import json
from typing import cast

import pytest

from app.errors import SlopError
from app.providers.mock import MockSTT
from tests.pipeline_support import make_job, make_pipeline_settings, transcribe_source
from tests.support import SENTENCE_DATA, requires_ffmpeg

pytestmark = requires_ffmpeg


def test_embedded_subtitles_are_used_instead_of_stt(
    synthetic_episode_mkv, tmp_path, mock_stt_options, mock_llm_options
):
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    job = make_job(settings, synthetic_episode_mkv, "embedded-subs")
    ctx = transcribe_source(settings, job)

    sentences = json.loads((job.workdir / "sentences.json").read_text())
    assert len(sentences) == len(SENTENCE_DATA)
    for sentence, (start, end, text) in zip(sentences, SENTENCE_DATA, strict=True):
        # Container-level precision: remuxing shifts timestamps by ~a frame.
        assert sentence["start"] == pytest.approx(start, abs=0.05)
        assert sentence["end"] == pytest.approx(end, abs=0.05)
        assert sentence["text"] == text

    assert cast(MockSTT, ctx.providers.stt).calls == []


def test_explicit_subtitles_are_preferred_over_embedded_subtitles(
    synthetic_episode_mkv, distinctive_srt, tmp_path, mock_stt_options, mock_llm_options
):
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    job = make_job(
        settings,
        synthetic_episode_mkv,
        "explicit-subs",
        subtitles_path=distinctive_srt,
    )
    transcribe_source(settings, job)

    sentences = json.loads((job.workdir / "sentences.json").read_text())
    assert [sentence["text"] for sentence in sentences] == [
        f"File cue {word}." for word in ("one", "two", "three", "four", "five", "six")
    ]


def test_unusable_embedded_subtitles_fall_back_to_stt(
    junk_subs_mkv, tmp_path, mock_stt_options, mock_llm_options
):
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    job = make_job(settings, junk_subs_mkv, "junk-subs")
    ctx = transcribe_source(settings, job, needs_audio=True)

    sentences = json.loads((job.workdir / "sentences.json").read_text())
    assert [sentence["text"] for sentence in sentences] == [text for _, _, text in SENTENCE_DATA]
    stt = cast(MockSTT, ctx.providers.stt)
    assert [path.name for path in stt.calls] == ["audio.wav"]


def test_unusable_explicit_subtitles_fail_without_falling_back(
    synthetic_video, tmp_path, mock_stt_options, mock_llm_options
):
    bad_subtitles = tmp_path / "brackets_only.srt"
    bad_subtitles.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\n[MUSIC PLAYING]\n",
        encoding="utf-8",
    )
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    job = make_job(
        settings,
        synthetic_video,
        "bad-explicit-subs",
        subtitles_path=bad_subtitles,
    )

    with pytest.raises(SlopError, match="no usable subtitle cues"):
        transcribe_source(settings, job)
