"""LLM #1 output: scene picks (sentence ranges) + whole-video summary,
and the resolved scenes with source-video timestamps."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

MAX_SUMMARY_WORDS = 500


class ScenePick(BaseModel):
    """A scene as the LLM expresses it: an inclusive range of sentence
    indices. Contiguity is enforced by construction — the schema cannot
    express a non-contiguous scene."""

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    reason: str = Field(min_length=1)
    importance: int = Field(ge=1, le=10)


class SelectionResult(BaseModel):
    """The validated raw LLM payload. ``summary`` is declared first so the
    model writes it before choosing scenes — it grounds the choices."""

    summary: str
    scenes: list[ScenePick]

    @field_validator("summary")
    @classmethod
    def summary_word_limit(cls, v: str) -> str:
        words = len(v.split())
        if words > MAX_SUMMARY_WORDS:
            raise ValueError(f"summary is {words} words; max is {MAX_SUMMARY_WORDS}")
        return v


class Scene(BaseModel):
    """A scene resolved against the transcript: the sentence range plus the
    original timestamps in the source video (start of the first sentence,
    end of the last). Attached after LLM validation — the LLM never sees
    timestamps."""

    position: int  # 1-based chronological position in the highlight video
    start_index: int
    end_index: int
    start_s: float
    end_s: float
    reason: str
    importance: int

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s
