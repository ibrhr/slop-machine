"""Slop Machine CLI."""

from __future__ import annotations

import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from app.config import Settings
from app.errors import SlopError
from app.logging import get_logger, setup_logging
from app.media.ffmpeg import FFmpeg
from app.models.job import STAGE_ORDER, Job, Stage
from app.models.timeline import AssemblyPlan
from app.pipeline.context import PipelineContext
from app.pipeline.runner import PipelineRunner
from app.providers.registry import build_providers

app = typer.Typer(help="Slop Machine — generate short-form highlight videos.", no_args_is_help=True)


class ContentTypeChoice(StrEnum):
    movie = "movie"
    episode = "episode"


# ------------------------------------------------------------------ helpers


def _load_settings(
    config: Path | None,
    profile: str | None,
    workdir: Path | None,
    device: str | None = None,
) -> Settings:
    settings = Settings.load(config)
    if profile is not None:
        settings.output.profile = profile
    if workdir is not None:
        settings.paths.workdir_root = workdir
    if device is not None:
        settings.device = device  # type: ignore[assignment]
    return settings


def _build_ctx(settings: Settings, job: Job, *, verbose: bool) -> PipelineContext:
    logger = setup_logging(verbose=verbose, log_file=job.workdir / "job.log")
    ffmpeg = FFmpeg(settings.paths.ffmpeg_bin, settings.paths.ffprobe_bin)
    providers = build_providers(settings)
    return PipelineContext(
        job=job, settings=settings, ffmpeg=ffmpeg, providers=providers, logger=logger
    )


def _find_job(workdir_root: Path, job_id: str) -> Job:
    """Find a job by exact id or unique id-prefix."""
    if not workdir_root.is_dir():
        raise SlopError(f"workdir root does not exist: {workdir_root}")
    candidates = sorted(
        p for p in workdir_root.iterdir() if p.is_dir() and (p / "job.json").is_file()
    )
    exact = [p for p in candidates if p.name == job_id]
    matches = exact or [p for p in candidates if p.name.startswith(job_id)]
    if not matches:
        raise SlopError(f"no job found matching {job_id!r} under {workdir_root}")
    if len(matches) > 1:
        names = ", ".join(p.name for p in matches)
        raise SlopError(f"job id {job_id!r} is ambiguous: {names}")
    return Job.model_validate_json((matches[0] / "job.json").read_text(encoding="utf-8"))


def _echo_job(job: Job) -> None:
    typer.echo(f"job:    {job.id}")
    typer.echo(f"show:   {job.show_name} ({job.content_type})")
    typer.echo(f"status: {job.status.value}")
    for record in job.stages:
        duration = f"{record.duration_s:.1f}s" if record.duration_s is not None else "-"
        line = f"  {record.stage.value:<18} {record.status.value:<8} {duration}"
        if record.error:
            line += f"  error: {record.error.splitlines()[0][:80]}"
        typer.echo(line)


# ----------------------------------------------------------------- commands


@app.command()
def run(
    video: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Input movie/episode file")
    ],
    name: Annotated[str, typer.Option("--name", "-n", help="Show name")],
    description: Annotated[
        str | None, typer.Option("--description", "-d", help="Episode/movie description")
    ] = None,
    content_type: Annotated[
        ContentTypeChoice, typer.Option("--type", "-t", help="movie or episode")
    ] = ContentTypeChoice.episode,
    subtitles: Annotated[
        Path | None,
        typer.Option(
            "--subtitles",
            "-s",
            exists=True,
            dir_okay=False,
            help="Subtitles file (srt/ass/vtt) to use as transcript; skips STT",
        ),
    ] = None,
    config: Annotated[
        Path | None, typer.Option("--config", "-c", help="Path to config TOML")
    ] = None,
    profile: Annotated[
        str | None, typer.Option("--profile", "-p", help="Output profile override")
    ] = None,
    workdir: Annotated[
        Path | None, typer.Option("--workdir", "-w", help="Workdir root override")
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    device: Annotated[
        str, typer.Option("--device", "-d", help="Inference device: cpu or gpu")
    ] = "gpu",
) -> None:
    """Run the full pipeline on a video."""
    try:
        settings = _load_settings(config, profile, workdir, device)
        job_id = Job.new_id(name)
        job = Job(
            id=job_id,
            video_path=video.resolve(),
            show_name=name,
            description=description,
            content_type=content_type.value,  # type: ignore[arg-type]
            workdir=(settings.paths.workdir_root / job_id).resolve(),
            subtitles_path=subtitles.resolve() if subtitles else None,
        )
        job.workdir.mkdir(parents=True, exist_ok=True)
        ctx = _build_ctx(settings, job, verbose=verbose)
        ctx.save_job()
        PipelineRunner(ctx).run()
    except SlopError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=1) from e

    report_path = job.workdir / "report.json"
    if report_path.is_file():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        typer.echo(f"\nDone: {report['output_path']} ({report['duration_s']:.1f}s)")
    else:  # subtitles stage may be unreachable in exotic configs
        typer.echo(f"\nDone: {job.workdir}")


@app.command()
def resume(
    job_id: Annotated[str, typer.Argument(help="Job id (or unique prefix)")],
    from_stage: Annotated[
        str | None, typer.Option("--from-stage", help="Re-run starting at this stage")
    ] = None,
    force: Annotated[bool, typer.Option("--force", "-f", help="Re-run all stages")] = False,
    config: Annotated[Path | None, typer.Option("--config", "-c")] = None,
    workdir: Annotated[Path | None, typer.Option("--workdir", "-w")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    device: Annotated[
        str, typer.Option("--device", "-d", help="Inference device: cpu or gpu")
    ] = "gpu",
) -> None:
    """Resume (or re-run stages of) an existing job."""
    try:
        settings = _load_settings(config, None, workdir, device)
        job = _find_job(settings.paths.workdir_root, job_id)
        stage = None
        if from_stage is not None:
            try:
                stage = Stage(from_stage)
            except ValueError:
                valid = ", ".join(s.value for s in STAGE_ORDER)
                raise SlopError(f"unknown stage {from_stage!r}; valid: {valid}") from None
        ctx = _build_ctx(settings, job, verbose=verbose)
        PipelineRunner(ctx).run(from_stage=stage, force=force)
    except SlopError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=1) from e
    typer.echo("Resume complete.")


@app.command()
def status(
    job_id: Annotated[str, typer.Argument(help="Job id (or unique prefix)")],
    workdir: Annotated[Path | None, typer.Option("--workdir", "-w")] = None,
) -> None:
    """Show stage status for a job."""
    try:
        settings = _load_settings(None, None, workdir)
        job = _find_job(settings.paths.workdir_root, job_id)
    except SlopError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=1) from e
    _echo_job(job)


@app.command(name="list")
def list_jobs(
    workdir: Annotated[Path | None, typer.Option("--workdir", "-w")] = None,
) -> None:
    """List all jobs."""
    settings = _load_settings(None, None, workdir)
    root = settings.paths.workdir_root
    if not root.is_dir():
        typer.echo("no jobs yet")
        return
    rows = []
    for path in sorted(root.iterdir()):
        job_file = path / "job.json"
        if path.is_dir() and job_file.is_file():
            job = Job.model_validate_json(job_file.read_text(encoding="utf-8"))
            rows.append((job.id, job.show_name, job.status.value))
    if not rows:
        typer.echo("no jobs yet")
        return
    for job_id, show_name, status_value in rows:
        typer.echo(f"{job_id:<45} {status_value:<8} {show_name}")


@app.command()
def plan(
    job_id: Annotated[str, typer.Argument(help="Job id (or unique prefix)")],
    workdir: Annotated[Path | None, typer.Option("--workdir", "-w")] = None,
) -> None:
    """Pretty-print the final assembly plan of a job."""
    try:
        settings = _load_settings(None, None, workdir)
        job = _find_job(settings.paths.workdir_root, job_id)
        plan_path = job.workdir / "plan.json"
        if not plan_path.is_file():
            raise SlopError("job has no plan.json yet (assemble_plan stage not done)")
        assembly = AssemblyPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    except SlopError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=1) from e

    typer.echo(
        f"plan: {len(assembly.items)} item(s), {assembly.total_duration:.1f}s "
        f"(llm target {assembly.llm_target_duration:.1f}s, hard cap {assembly.max_duration:.1f}s)"
    )
    for i, item in enumerate(assembly.items):
        span = f"[{item.source_start:7.1f} - {item.source_end:7.1f}]"
        typer.echo(
            f"  {i:>2}. scene      #{item.position} {span} "
            f"importance={item.importance} — {item.reason[:60]}"
        )
        if item.preroll_start is not None:
            typer.echo(f"       pre-roll    [{item.preroll_start:7.1f} - {item.source_start:7.1f}]")
        for overlay in item.overlays:
            marker = f" [{overlay.fallback_used}]" if overlay.fallback_used else ""
            ospan = f"[{overlay.overlay_start:7.1f} - {overlay.overlay_end:7.1f}]"
            typer.echo(
                f"       commentary after_scene={overlay.anchor} span={ospan}{marker}"
                f" — {overlay.text[:60]}"
            )
    if assembly.dropped_scenes:
        typer.echo(f"dropped: {[s.position for s in assembly.dropped_scenes]}")
    for warning in assembly.warnings:
        typer.echo(f"warning: {warning}")


def main() -> None:
    get_logger()  # ensure namespace exists
    app()


if __name__ == "__main__":
    main()
