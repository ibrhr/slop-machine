"""End-to-end: full pipeline on the synthetic video with mock providers."""

from __future__ import annotations

import json

import pytest

from app.media.ffmpeg import FFmpeg
from app.models.job import Stage, StageStatus
from app.models.timeline import AssemblyPlan
from tests.pipeline_support import make_job, make_pipeline_settings, run_pipeline
from tests.support import requires_ffmpeg

pytestmark = requires_ffmpeg

# 3 scenes * 4.4s, plus TTS-derived lead-ins of 2.5s and 3.3s.
EXPECTED_TOTAL_S = 3 * 4.4 + 2.5 + 3.3


def test_full_pipeline(synthetic_video, tmp_path, mock_stt_options, mock_llm_options):
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    job = make_job(settings, synthetic_video, "e2e-full")
    run_pipeline(settings, job)

    workdir = job.workdir

    # --- artifacts exist
    for name in (
        "media.json",
        "audio.wav",
        "silences.json",
        "sentences.json",
        "selection.json",
        "scenes.json",
        "commentary.json",
        "tts.json",
        "plan.json",
        "final_audio.m4a",
        "final_segments.json",
        "captions.ass",
        "captions.json",
        "output.mp4",
        "report.json",
        "job.json",
    ):
        assert (workdir / name).is_file(), f"missing artifact {name}"

    # Commentary is synthesized before the cuts are finalized. The cold open
    # cannot fit before source time 1.0, so it freezes scene #1's first frame;
    # the bridge has enough room to borrow real footage before scene #3.
    plan = AssemblyPlan.model_validate_json((workdir / "plan.json").read_text())
    assert len(plan.items) == 3
    assert plan.total_duration == pytest.approx(EXPECTED_TOTAL_S, abs=0.2)
    assert plan.dropped_scenes == []
    first, _, third = plan.items
    assert first.render_start == pytest.approx(first.source_start)
    assert first.lead == pytest.approx(2.5)
    assert first.overlays[0].overlay_end == pytest.approx(first.source_start)
    assert third.render_start == pytest.approx(21.7)
    assert third.lead == pytest.approx(0.0)
    assert third.overlays[0].overlay_end == pytest.approx(third.source_start)

    # --- captions were generated and burned
    ass_text = (workdir / "captions.ass").read_text()
    assert ass_text.count("Dialogue:") > 0
    # active-word highlighting, in whatever colour is configured
    assert f"{{\\1c{settings.subtitles.highlight_color}&}}" in ass_text

    # --- the narration is captioned with the text we synthesized. MockSTT
    # returns the source sentences for any audio, so it never "hears" the
    # commentary — only the substitution can put these words on screen.
    commentary = json.loads((workdir / "commentary.json").read_text())
    for line in commentary["commentaries"]:
        for word in line["text"].rstrip(".").split():
            assert word in ass_text, f"narration word {word!r} missing from the captions"

    # --- report
    report = json.loads((workdir / "report.json").read_text())
    assert report["within_hard_cap"] is True
    assert report["part_count"] == 3
    assert report["subtitle_events"] > 0
    assert report["subtitle_fallback"] is None

    # --- output video: real duration close to the plan, under the hard cap
    ff = FFmpeg()
    info = ff.probe(workdir / "output.mp4")
    assert info.has_video and info.has_audio
    assert info.duration_s == pytest.approx(EXPECTED_TOTAL_S, abs=1.5)
    assert info.duration_s <= settings.selection.max_duration_s + 0.5

    # --- job status
    assert job.status == StageStatus.DONE

    # --- resume with no stage override is a no-op
    output_mtime = (workdir / "output.mp4").stat().st_mtime_ns
    run_pipeline(settings, job)
    assert (workdir / "output.mp4").stat().st_mtime_ns == output_mtime

    # --- resume from render re-runs that stage only
    sentences_mtime = (workdir / "sentences.json").stat().st_mtime_ns
    run_pipeline(settings, job, from_stage=Stage.RENDER)
    assert (workdir / "sentences.json").stat().st_mtime_ns == sentences_mtime
    assert (workdir / "output.mp4").stat().st_mtime_ns != output_mtime


def test_full_pipeline_subtitles_disabled(
    synthetic_video, tmp_path, mock_stt_options, mock_llm_options
):
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    settings.subtitles.enabled = False
    job = make_job(settings, synthetic_video, "e2e-nosubs")
    run_pipeline(settings, job)

    assert (job.workdir / "output.mp4").is_file()
    # Nothing is captioned: the ASS carries no dialogue lines.
    assert "Dialogue:" not in (job.workdir / "captions.ass").read_text()
    report = json.loads((job.workdir / "report.json").read_text())
    assert report["subtitles_enabled"] is False
    assert report["subtitle_events"] == 0
