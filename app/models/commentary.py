"""LLM #2 output: narrative-bridge commentaries anchored to scenes."""

from __future__ import annotations

from pydantic import BaseModel, Field


class Commentary(BaseModel):
    """A voice-over narration. ``after_scene`` anchors it to the selected
    scene sequence: 0 = cold open before scene #1; k = a bridge after scene
    #k that plays immediately before scene #(k + 1)."""

    after_scene: int = Field(ge=0)
    text: str


class CommentaryPlan(BaseModel):
    commentaries: list[Commentary]
