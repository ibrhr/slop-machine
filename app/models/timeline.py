"""Assembly timeline: the final ordered list of scene clips to render."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field


class CommentaryOverlay(BaseModel):
    """A TTS narration immediately before a selected scene.

    ``overlay_start``/``overlay_end`` use source-timeline coordinates. They
    may precede the rendered source cut when placement has to freeze the
    scene's first frame (recorded in ``fallback_used``).
    """

    # Original anchor from the LLM plan (0 = cold open, k = after scene #k).
    anchor: int
    text: str
    tts_path: Path
    # Duration of the synthesized TTS audio itself.
    tts_duration: float
    overlay_start: float
    overlay_end: float
    # None when real pre-roll footage is used; otherwise names the fallback.
    fallback_used: str | None = None

    @property
    def duration(self) -> float:
        return self.overlay_end - self.overlay_start


class SceneClip(BaseModel):
    """A selected scene cut, optionally preceded by commentary footage."""

    # 1-based position in the originally selected scene sequence.
    position: int
    # Inclusive sentence range in the source transcript (provenance).
    start_index: int
    end_index: int
    # The selected scene itself. Commentary never consumes this range.
    source_start: float
    source_end: float
    # Earlier source footage borrowed for a commentary lead-in. None means the
    # rendered source cut begins at source_start (possibly after a frozen lead).
    preroll_start: float | None = None
    reason: str
    importance: int
    overlays: list[CommentaryOverlay] = Field(default_factory=list)

    @property
    def duration(self) -> float:
        """Duration of the selected scene, excluding its commentary lead-in."""
        return self.source_end - self.source_start

    @property
    def render_start(self) -> float:
        """Source time where the rendered cut begins."""
        return self.preroll_start if self.preroll_start is not None else self.source_start

    @property
    def lead(self) -> float:
        """Frozen first-frame duration before the rendered source cut."""
        return max([0.0] + [self.render_start - o.overlay_start for o in self.overlays])

    @property
    def trail(self) -> float:
        """Freeze-frame extension after the scene, for narration spilling late."""
        return max([0.0] + [o.overlay_end - self.source_end for o in self.overlays])

    @property
    def part_duration(self) -> float:
        """Selected scene plus borrowed or frozen commentary lead-in."""
        return self.lead + (self.source_end - self.render_start) + self.trail


class AssemblyPlan(BaseModel):
    items: list[SceneClip]
    total_duration: float
    llm_target_duration: float
    max_duration: float
    dropped_scenes: list[SceneClip] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def narration_spans(self) -> list[tuple[float, float, str]]:
        """Every narration as ``(start, end, text)`` in *output* time.

        The TTS starts at the overlay's opening and runs for its own duration
        (the rest of the overlay window is the trailing pad). Captions use this
        to show the narration we actually synthesized instead of what STT
        guessed it said.
        """
        spans: list[tuple[float, float, str]] = []
        offset = 0.0
        for item in self.items:
            for overlay in item.overlays:
                start = offset + item.lead + (overlay.overlay_start - item.render_start)
                spans.append(
                    (round(start, 3), round(start + overlay.tts_duration, 3), overlay.text)
                )
            offset += item.part_duration
        return spans
