"""Shared setup for pipeline integration and end-to-end tests."""

from __future__ import annotations

from pathlib import Path

from app.config import Settings
from app.logging import get_logger
from app.media.ffmpeg import FFmpeg
from app.models.job import Job, Stage
from app.pipeline import stages
from app.pipeline.context import PipelineContext
from app.pipeline.runner import PipelineRunner
from app.providers.registry import build_providers

TTS_SECONDS_PER_WORD = 0.4
COMMENTARY_PAD_S = 0.5


def make_pipeline_settings(tmp_path: Path, stt_options: dict, llm_options: dict) -> Settings:
    settings = Settings()
    settings.paths.workdir_root = tmp_path / "runs"
    settings.providers.stt.options = stt_options
    settings.providers.llm.options = llm_options
    settings.providers.tts.options = {"seconds_per_word": TTS_SECONDS_PER_WORD}
    settings.commentary.pad_s = COMMENTARY_PAD_S
    # Profile filtergraphs have dedicated real-ffmpeg integration coverage.
    # End-to-end behavior only needs a real encoded output, so preserve the
    # fixture's small dimensions.
    settings.output.profile = "preserve"
    settings.output.fps = 5.0
    settings.output.preset = "ultrafast"
    settings.output.crf = 23
    return settings


def make_job(
    settings: Settings,
    video: Path,
    job_id: str,
    *,
    subtitles_path: Path | None = None,
) -> Job:
    job = Job(
        id=job_id,
        video_path=video,
        show_name="Test Show",
        description="test run",
        content_type="episode",
        workdir=(settings.paths.workdir_root / job_id).resolve(),
        subtitles_path=subtitles_path,
    )
    job.workdir.mkdir(parents=True, exist_ok=True)
    return job


def build_pipeline_context(settings: Settings, job: Job) -> PipelineContext:
    return PipelineContext(
        job=job,
        settings=settings,
        ffmpeg=FFmpeg(settings.paths.ffmpeg_bin, settings.paths.ffprobe_bin),
        providers=build_providers(settings),
        logger=get_logger("tests.pipeline"),
    )


def run_pipeline(
    settings: Settings,
    job: Job,
    *,
    from_stage: Stage | None = None,
) -> PipelineRunner:
    ctx = build_pipeline_context(settings, job)
    ctx.save_job()
    runner = PipelineRunner(ctx)
    runner.run(from_stage=from_stage)
    return runner


def transcribe_source(
    settings: Settings,
    job: Job,
    *,
    needs_audio: bool = False,
) -> PipelineContext:
    """Run the real media/transcript boundary without unrelated render stages."""
    ctx = build_pipeline_context(settings, job)
    ctx.save_job()
    stages.stage_probe(ctx)
    if needs_audio:
        stages.stage_extract_audio(ctx)
    stages.stage_transcribe(ctx)
    return ctx
