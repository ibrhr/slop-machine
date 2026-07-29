"""Pipeline stages. Each stage reads its inputs from workdir artifacts and
writes its own — this is what makes resume work naturally."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field

from app.errors import BudgetError, JobError, SlopError, SubtitlesError
from app.media.assembler import render_audio, render_video
from app.media.profiles import OutputProfile, get_profile, resolve_output_fps
from app.media.subrip import parse_srt
from app.media.subtitles import write_ass
from app.models.commentary import Commentary, CommentaryPlan
from app.models.job import Stage
from app.models.media import MediaInfo
from app.models.selection import Scene, SelectionResult
from app.models.timeline import AssemblyPlan, SceneClip
from app.models.transcript import Sentence, STTSegment
from app.pipeline.context import PipelineContext
from app.services.budgeting import fit_to_budget, resolve_anchors
from app.services.captions import (
    CaptionEvent,
    build_caption_events,
    replace_known_narration,
    words_from_segments,
)
from app.services.commentary import plan_commentary
from app.services.placement import OverlayRequest, layout_overlays
from app.services.scene_selection import select_scenes
from app.services.sentences import (
    pick_subtitle_stream,
    sentences_from_cues,
    sentences_from_segments,
)

# Artifact(s) each stage must produce; used by the runner for resume checks.
STAGE_ARTIFACTS: dict[Stage, list[str]] = {
    Stage.PROBE: ["media.json"],
    Stage.EXTRACT_AUDIO: ["audio.wav"],
    Stage.DETECT_SILENCE: ["silences.json"],
    Stage.TRANSCRIBE: ["sentences.json"],
    Stage.SELECT_SCENES: ["selection.json", "scenes.json"],
    Stage.PLAN_COMMENTARY: ["commentary.json"],
    Stage.SYNTHESIZE: ["tts.json"],
    Stage.ASSEMBLE_PLAN: ["plan.json"],
    Stage.RENDER_AUDIO: ["final_audio.m4a"],
    Stage.TRANSCRIBE_FINAL: ["final_segments.json"],
    Stage.SUBTITLES: ["captions.ass", "captions.json"],
    Stage.RENDER: ["output.mp4", "report.json"],
}

FINAL_DURATION_TOLERANCE_S = 0.5
FALLBACK_FPS = 25.0


def _output_profile(ctx: PipelineContext) -> tuple[OutputProfile, MediaInfo]:
    """The profile this job renders through, at the source's own frame rate
    unless the config forces one, capped at max_fps."""
    media = ctx.load_model("media.json", MediaInfo)
    cfg = ctx.settings.output
    fps = resolve_output_fps(
        configured_fps=cfg.fps,
        source_fps=media.fps,
        max_fps=cfg.max_fps,
        fallback_fps=FALLBACK_FPS,
    )
    profile = get_profile(
        cfg.profile,
        fps=fps,
        crop_width_ratio=cfg.crop_width_ratio,
        blur_render_scale=cfg.blur_render_scale,
    )
    return profile, media


class TTSEntry(BaseModel):
    after_scene: int
    text: str
    path: Path
    duration_s: float


class Report(BaseModel):
    output_path: Path
    duration_s: float
    within_hard_cap: bool
    part_count: int
    subtitle_events: int = 0
    subtitle_fallback: str | None = None
    subtitles_enabled: bool = True
    dropped_scenes: int = 0
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------- S1


def stage_probe(ctx: PipelineContext) -> None:
    info = ctx.ffmpeg.probe(ctx.job.video_path)
    if not info.has_video:
        raise JobError(f"input has no video stream: {ctx.job.video_path}")
    if not info.has_audio:
        raise JobError(f"input has no audio stream: {ctx.job.video_path}")
    ctx.save_model("media.json", info)
    ctx.logger.info(
        "probe: %.1fs, %sx%s, %.2f fps",
        info.duration_s,
        info.width,
        info.height,
        info.fps or 0.0,
    )


# ---------------------------------------------------------------------- S2


def stage_extract_audio(ctx: PipelineContext) -> None:
    out = ctx.ffmpeg.extract_audio(ctx.job.video_path, ctx.path("audio.wav"))
    ctx.logger.info("extracted audio -> %s", out)


# ---------------------------------------------------------------------- S3


def stage_detect_silence(ctx: PipelineContext) -> None:
    media = ctx.load_model("media.json", MediaInfo)
    silences = ctx.ffmpeg.detect_silence(
        ctx.path("audio.wav"),
        noise_db=ctx.settings.silence.noise_db,
        min_duration_s=ctx.settings.silence.min_duration_s,
        total_duration_s=media.duration_s,
    )
    ctx.save_models("silences.json", silences)
    ctx.logger.info("detected %d silence interval(s)", len(silences))


# ---------------------------------------------------------------------- S4


def _sentences_from_subtitles(ctx: PipelineContext) -> list[Sentence] | None:
    """Transcript from subtitles, when available. Precedence: the job's
    explicit subtitles file, then an embedded stream in the configured
    language. Returns None when there is no usable subtitle source (STT is
    the last resort)."""
    srt_path = ctx.path("source_subtitles.srt")

    if ctx.job.subtitles_path is not None:
        ctx.ffmpeg.extract_subtitles(ctx.job.subtitles_path, srt_path)
        sentences = sentences_from_cues(parse_srt(srt_path.read_text(encoding="utf-8")))
        if not sentences:
            raise SlopError(f"no usable subtitle cues in {ctx.job.subtitles_path}")
        ctx.logger.info(
            "transcribed %d sentence(s) from subtitles file %s",
            len(sentences),
            ctx.job.subtitles_path,
        )
        return sentences

    media = ctx.load_model("media.json", MediaInfo)
    stream = pick_subtitle_stream(media.subtitle_streams, ctx.settings.language)
    if stream is None:
        return None
    ctx.ffmpeg.extract_subtitles(ctx.job.video_path, srt_path, stream_index=stream.index)
    sentences = sentences_from_cues(parse_srt(srt_path.read_text(encoding="utf-8")))
    if not sentences:
        ctx.logger.warning(
            "embedded subtitle stream #%d yielded no sentences; falling back to STT",
            stream.index,
        )
        return None
    ctx.logger.info(
        "transcribed %d sentence(s) from embedded subtitle stream #%d (%s)",
        len(sentences),
        stream.index,
        stream.language,
    )
    return sentences


def stage_transcribe(ctx: PipelineContext) -> None:
    sentences = _sentences_from_subtitles(ctx)
    if sentences is None:
        segments = ctx.providers.stt.transcribe(
            ctx.path("audio.wav"), language=ctx.settings.language
        )
        sentences = sentences_from_segments(segments)
        ctx.logger.info("transcribed %d sentence(s) via STT", len(sentences))
    if not sentences:
        raise SlopError("no transcript sentences for the source video")
    ctx.save_models("sentences.json", sentences)


# ---------------------------------------------------------------------- S5


def stage_select_scenes(ctx: PipelineContext) -> None:
    sentences = ctx.load_models("sentences.json", Sentence)
    selection, scenes = select_scenes(
        ctx.providers.llm,
        show_name=ctx.job.show_name,
        description=ctx.job.description,
        content_type=ctx.job.content_type,
        sentences=sentences,
        cfg=ctx.settings.selection,
    )
    ctx.save_model("selection.json", selection)
    ctx.save_models("scenes.json", scenes)
    ctx.logger.info(
        "selected %d scene(s): %s",
        len(scenes),
        [
            f"sentences {s.start_index}-{s.end_index} ({s.start_s:.1f}-{s.end_s:.1f}s)"
            for s in scenes
        ],
    )


# ---------------------------------------------------------------------- S6


def stage_plan_commentary(ctx: PipelineContext) -> None:
    sentences = ctx.load_models("sentences.json", Sentence)
    selection = ctx.load_model("selection.json", SelectionResult)
    scenes = ctx.load_models("scenes.json", Scene)
    plan = plan_commentary(
        ctx.providers.llm,
        show_name=ctx.job.show_name,
        content_type=ctx.job.content_type,
        summary=selection.summary,
        scenes=scenes,
        sentences=sentences,
        cfg=ctx.settings.commentary,
    )
    ctx.save_model("commentary.json", plan)
    ctx.logger.info("planned %d commentary(ies)", len(plan.commentaries))


# ---------------------------------------------------------------------- S8


def stage_synthesize(ctx: PipelineContext) -> None:
    plan = ctx.load_model("commentary.json", CommentaryPlan)
    entries: list[TTSEntry] = []
    for i, commentary in enumerate(plan.commentaries):
        out_path = ctx.path("tts", f"{i:02d}.wav")
        result = ctx.providers.tts.synthesize(
            commentary.text, voice=ctx.settings.tts.voice, out_path=out_path
        )
        entries.append(
            TTSEntry(
                after_scene=commentary.after_scene,
                text=commentary.text,
                path=result.path,
                duration_s=result.duration_s,
            )
        )
        ctx.logger.info("tts %d: %.2fs — %s", i, result.duration_s, commentary.text[:50])
    ctx.save_models("tts.json", entries)


# ---------------------------------------------------------------------- S9


def stage_assemble_plan(ctx: PipelineContext) -> None:
    resolved_scenes = ctx.load_models("scenes.json", Scene)
    comm_plan = ctx.load_model("commentary.json", CommentaryPlan)
    tts_entries = ctx.load_models("tts.json", TTSEntry)
    media = ctx.load_model("media.json", MediaInfo)
    settings = ctx.settings

    scenes: list[SceneClip] = [
        SceneClip(
            position=s.position,
            start_index=s.start_index,
            end_index=s.end_index,
            source_start=s.start_s,
            source_end=min(s.end_s, media.duration_s),
            reason=s.reason,
            importance=s.importance,
        )
        for s in resolved_scenes
    ]

    budget = fit_to_budget(
        scenes,
        llm_target_s=settings.selection.llm_target_duration_s,
        max_duration_s=settings.selection.max_duration_s,
    )

    if len(tts_entries) != len(comm_plan.commentaries):
        raise JobError(
            f"tts.json has {len(tts_entries)} entries but commentary plan has "
            f"{len(comm_plan.commentaries)}; re-run from stage 'synthesize'"
        )
    paired: list[tuple[Commentary, TTSEntry]] = []
    for commentary, entry in zip(comm_plan.commentaries, tts_entries, strict=True):
        if entry.after_scene != commentary.after_scene or entry.text != commentary.text:
            raise JobError(
                "tts.json does not match commentary.json; re-run from stage 'synthesize'"
            )
        paired.append((commentary, entry))

    def place_commentary(kept: list[SceneClip]) -> list[SceneClip]:
        resolved = resolve_anchors(
            [commentary.after_scene for commentary, _ in paired],
            kept,
        )
        by_scene: dict[int, list[OverlayRequest]] = {}
        for (commentary, entry), attach_to in zip(paired, resolved, strict=True):
            by_scene.setdefault(attach_to, []).append(
                OverlayRequest(
                    anchor=commentary.after_scene,
                    text=commentary.text,
                    tts_path=entry.path,
                    tts_duration=entry.duration_s,
                )
            )

        previous_end = 0.0
        for scene in kept:
            layout = layout_overlays(
                scene_position=scene.position,
                scene_start=scene.source_start,
                scene_end=scene.source_end,
                available_start=previous_end,
                requests=by_scene.get(scene.position, []),
                pad_s=settings.commentary.pad_s,
            )
            scene.preroll_start = (
                layout.clip_start if layout.clip_start < scene.source_start else None
            )
            scene.overlays = layout.overlays
            previous_end = scene.source_end
        return kept

    items = place_commentary(budget.kept)
    total = round(sum(scene.part_duration for scene in items), 3)
    max_duration = settings.selection.max_duration_s
    while total > max_duration and len(budget.kept) > 1:
        victim = min(budget.kept, key=lambda scene: (scene.importance, -scene.position))
        budget.kept.remove(victim)
        victim.preroll_start = None
        victim.overlays = []
        budget.dropped.append(victim)
        items = place_commentary(budget.kept)
        total = round(sum(scene.part_duration for scene in items), 3)

    if total > max_duration:
        raise BudgetError(
            f"cannot fit content and commentary into {max_duration:.1f}s hard cap: "
            f"the final scene and its lead-in need {total:.1f}s"
        )

    budget.total_duration = total
    budget.refresh_warnings(
        llm_target_s=settings.selection.llm_target_duration_s,
        max_duration_s=max_duration,
    )
    for warning in budget.warnings:
        ctx.logger.warning("budget: %s", warning)

    for scene in items:
        for overlay in scene.overlays:
            if overlay.fallback_used is not None:
                ctx.logger.warning(
                    "commentary %.40s: %s before scene #%d",
                    overlay.text,
                    overlay.fallback_used,
                    scene.position,
                )

    plan = AssemblyPlan(
        items=items,
        total_duration=total,
        llm_target_duration=settings.selection.llm_target_duration_s,
        max_duration=settings.selection.max_duration_s,
        dropped_scenes=budget.dropped,
        warnings=budget.warnings,
    )
    ctx.save_model("plan.json", plan)
    ctx.logger.info(
        "assembly plan: %d item(s), %.1fs total (cap %.1fs)",
        len(items),
        total,
        plan.max_duration,
    )


# --------------------------------------------------------------------- S10


def stage_render_audio(ctx: PipelineContext) -> None:
    plan = ctx.load_model("plan.json", AssemblyPlan)
    profile, _ = _output_profile(ctx)
    out = render_audio(
        plan,
        src_video=ctx.job.video_path,
        dst=ctx.path("final_audio.m4a"),
        ffmpeg=ctx.ffmpeg,
        fps=profile.fps,
        output_cfg=ctx.settings.output,
        bg_audio_volume=ctx.settings.placement.bg_audio_volume,
    )
    info = ctx.ffmpeg.probe(out)
    ctx.logger.info("rendered final audio: %.1fs", info.duration_s)


# --------------------------------------------------------------------- S10


def stage_transcribe_final(ctx: PipelineContext) -> None:
    """Transcribe the finished audio track — the exact audio that ships, so
    captions can never drift from what the viewer hears."""
    segments = ctx.providers.stt.transcribe(
        ctx.path("final_audio.m4a"), language=ctx.settings.language
    )
    if not segments:
        raise SlopError("STT returned no segments for the final audio")
    ctx.save_models("final_segments.json", segments)
    ctx.logger.info("final audio transcribed: %d segment(s)", len(segments))


# --------------------------------------------------------------------- S11


class _CaptionStats(BaseModel):
    events: int = 0
    fallback: str | None = None


def stage_subtitles(ctx: PipelineContext) -> None:
    """Build captions.ass. Always written (empty when subtitles are disabled)
    so the render stage has one unconditional input."""
    settings = ctx.settings
    profile, media = _output_profile(ctx)
    source = (media.width or 1920, media.height or 1080)
    play_res = profile.play_res(*source)
    margin_v = profile.caption_margin_v(*source, position=settings.subtitles.v_position)

    events: list[CaptionEvent] = []
    stats = _CaptionStats()
    if settings.subtitles.enabled:
        segments = ctx.load_models("final_segments.json", STTSegment)
        words, fallback = words_from_segments(
            segments, require_word_timings=settings.subtitles.require_word_timings
        )
        if fallback:
            ctx.logger.warning("subtitles: word-timing fallback used: %s", fallback)
        stats.fallback = fallback

        plan = ctx.load_model("plan.json", AssemblyPlan)
        narrations = plan.narration_spans()
        words = replace_known_narration(words, narrations)
        if narrations:
            ctx.logger.info("captions: restored %d narration line(s) verbatim", len(narrations))

        events = build_caption_events(
            words,
            settings.subtitles,
            breaks=[t for start, end, _ in narrations for t in (start, end)],
        )
        if not events:
            raise SubtitlesError("no caption events could be built from the final transcript")
        stats.events = len(events)

    write_ass(
        events,
        ctx.path("captions.ass"),
        play_res=play_res,
        margin_v=margin_v,
        cfg=settings.subtitles,
    )
    ctx.save_model("captions.json", stats)
    ctx.logger.info(
        "wrote %d caption event(s) -> captions.ass (%dx%d, margin_v=%d)",
        len(events),
        *play_res,
        margin_v,
    )


# --------------------------------------------------------------------- S12


def stage_render(ctx: PipelineContext) -> None:
    """The job's only video encode: cut, normalize, concat, burn captions."""
    settings = ctx.settings
    plan = ctx.load_model("plan.json", AssemblyPlan)
    profile, _ = _output_profile(ctx)
    output_path = render_video(
        plan,
        src_video=ctx.job.video_path,
        dst=ctx.path("output.mp4"),
        ffmpeg=ctx.ffmpeg,
        profile=profile,
        output_cfg=settings.output,
        audio=ctx.path("final_audio.m4a"),
        ass_path=ctx.path("captions.ass"),
    )

    info = ctx.ffmpeg.probe(output_path)
    max_duration = settings.selection.max_duration_s
    within_cap = info.duration_s <= max_duration + FINAL_DURATION_TOLERANCE_S
    if not within_cap:
        raise SlopError(
            f"final video is {info.duration_s:.1f}s, exceeding the {max_duration:.1f}s "
            "hard cap (plus tolerance). See plan.json for details."
        )

    stats = ctx.load_model("captions.json", _CaptionStats)
    report = Report(
        output_path=output_path,
        duration_s=round(info.duration_s, 3),
        within_hard_cap=within_cap,
        part_count=len(plan.items),
        subtitle_events=stats.events,
        subtitle_fallback=stats.fallback,
        subtitles_enabled=settings.subtitles.enabled,
        dropped_scenes=len(plan.dropped_scenes),
        warnings=plan.warnings,
    )
    ctx.save_model("report.json", report)
    ctx.logger.info("done: %s (%.1fs)", output_path, info.duration_s)
