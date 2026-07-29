"""Render an AssemblyPlan into media.

Two passes, in this order:

1. :func:`render_audio` builds the finished audio track of the whole timeline
   (scene audio dipped under narration, narrations mixed in, concatenated,
   loudness-normalized). Audio-only, so it costs seconds.
2. :func:`render_video` does the *single* video encode: every scene cut,
   normalized to the output profile, freeze-padded, concatenated, captions
   burned in — with the audio from step 1 muxed in untouched.

Splitting them is what lets the final video be transcribed for captions
without paying for a second full encode: the transcript is taken from the
audio of step 1, which is bit-for-bit the audio that ships.
"""

from __future__ import annotations

from pathlib import Path

from app.config import OutputSettings
from app.errors import SlopError
from app.logging import get_logger
from app.media.ffmpeg import FFmpeg, TimelineSegment
from app.media.profiles import OutputProfile
from app.models.timeline import AssemblyPlan

logger = get_logger("assembler")


def _segments(plan: AssemblyPlan) -> list[TimelineSegment]:
    if not plan.items:
        raise SlopError("cannot render an empty assembly plan")
    return [
        TimelineSegment(
            start=item.render_start,
            end=item.source_end,
            lead=item.lead,
            trail=item.trail,
            overlays=tuple((o.tts_path, o.overlay_start, o.overlay_end) for o in item.overlays),
        )
        for item in plan.items
    ]


def render_audio(
    plan: AssemblyPlan,
    *,
    src_video: Path,
    dst: Path,
    ffmpeg: FFmpeg,
    fps: float,
    output_cfg: OutputSettings,
    bg_audio_volume: float,
) -> Path:
    """Render the timeline's finished audio track."""
    segments = _segments(plan)
    for item in plan.items:
        freeze = any(o.fallback_used for o in item.overlays)
        logger.info(
            "audio: scene #%s [%.1f-%.1f] + %d overlay(s)%s",
            item.position,
            item.source_start,
            item.source_end,
            len(item.overlays),
            " FREEZE-FRAME" if freeze else "",
        )
    ffmpeg.render_timeline_audio(
        src_video,
        segments,
        dst,
        fps=fps,
        bg_audio_volume=bg_audio_volume,
        loudness_i=output_cfg.loudness_i,
        loudness_tp=output_cfg.loudness_tp,
        loudness_lra=output_cfg.loudness_lra,
        audio_bitrate_kbps=output_cfg.audio_bitrate_kbps,
    )
    logger.info("rendered timeline audio (%d scene(s)) -> %s", len(segments), dst)
    return dst


def render_video(
    plan: AssemblyPlan,
    *,
    src_video: Path,
    dst: Path,
    ffmpeg: FFmpeg,
    profile: OutputProfile,
    output_cfg: OutputSettings,
    audio: Path,
    ass_path: Path,
) -> Path:
    """Render the final video — the job's only video encode."""
    segments = _segments(plan)
    ffmpeg.render_timeline_video(
        src_video,
        segments,
        dst,
        audio=audio,
        ass_path=ass_path,
        profile=profile,
        crf=output_cfg.crf,
        preset=output_cfg.preset,
    )
    logger.info("encoded %d scene(s) with captions -> %s", len(segments), dst)
    return dst
