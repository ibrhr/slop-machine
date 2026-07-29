"""Place every narration in a lead-in before its target scene.

The selected scene is never consumed by commentary. Placement first tries to
borrow enough source footage between the previous kept scene and this scene.
If the complete lead-in does not fit, the renderer instead freezes the target
scene's first frame for the complete lead-in. It never mixes borrowed footage
with a partial freeze.

Commentaries that converge on one scene after budgeting stack in anchor order.
The source audio under borrowed footage is dipped by the renderer; frozen
lead-ins are silent until TTS is mixed over them.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.models.timeline import CommentaryOverlay

if TYPE_CHECKING:
    from pathlib import Path


@dataclass
class OverlayRequest:
    """Everything needed to place one commentary before a scene."""

    anchor: int
    text: str
    tts_path: Path
    tts_duration: float


@dataclass
class OverlayLayout:
    """The rendered cut start and commentary overlays for one scene."""

    clip_start: float
    overlays: list[CommentaryOverlay]


def layout_overlays(
    *,
    scene_position: int,
    scene_start: float,
    scene_end: float,
    available_start: float,
    requests: list[OverlayRequest],
    pad_s: float,
) -> OverlayLayout:
    """Compute a scene's pre-roll after actual TTS durations are known."""
    del scene_position  # Retained in the interface for useful caller context.
    if not requests:
        return OverlayLayout(clip_start=scene_start, overlays=[])
    if scene_end <= scene_start:
        raise ValueError(f"invalid scene range: {scene_start}..{scene_end}")

    ordered = sorted(requests, key=lambda request: request.anchor)
    total = sum(request.tts_duration + pad_s for request in ordered)
    overlay_start = scene_start - total
    can_borrow = overlay_start >= max(0.0, min(available_start, scene_start))
    clip_start = overlay_start if can_borrow else scene_start
    fallback = None if can_borrow else "freeze_frame"

    placed: list[CommentaryOverlay] = []
    cursor = overlay_start
    for request in ordered:
        end = cursor + request.tts_duration + pad_s
        placed.append(
            CommentaryOverlay(
                anchor=request.anchor,
                text=request.text,
                tts_path=request.tts_path,
                tts_duration=request.tts_duration,
                overlay_start=round(cursor, 3),
                overlay_end=round(end, 3),
                fallback_used=fallback,
            )
        )
        cursor = end

    return OverlayLayout(clip_start=round(clip_start, 3), overlays=placed)
