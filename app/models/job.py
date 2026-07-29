"""Job model: one pipeline run over one input video."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from app.config import ContentType


class Stage(StrEnum):
    PROBE = "probe"
    EXTRACT_AUDIO = "extract_audio"
    DETECT_SILENCE = "detect_silence"
    TRANSCRIBE = "transcribe"
    SELECT_SCENES = "select_scenes"
    PLAN_COMMENTARY = "plan_commentary"
    SYNTHESIZE = "synthesize"
    ASSEMBLE_PLAN = "assemble_plan"
    # Audio is rendered first so captions can be built from the finished audio
    # without a throwaway video encode; RENDER is then the only video pass.
    RENDER_AUDIO = "render_audio"
    TRANSCRIBE_FINAL = "transcribe_final"
    SUBTITLES = "subtitles"
    RENDER = "render"


STAGE_ORDER: list[Stage] = list(Stage)


class StageStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


class StageRecord(BaseModel):
    stage: Stage
    status: StageStatus = StageStatus.PENDING
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None

    @property
    def duration_s(self) -> float | None:
        if self.started_at is None or self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


class Job(BaseModel):
    id: str
    video_path: Path
    show_name: str
    description: str | None = None
    content_type: ContentType = "episode"
    workdir: Path
    # Optional external subtitles file; when set, it is the transcript source
    # (takes precedence over embedded subtitle streams; STT is skipped).
    subtitles_path: Path | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    stages: list[StageRecord] = Field(
        default_factory=lambda: [StageRecord(stage=s) for s in STAGE_ORDER]
    )

    @classmethod
    def new_id(cls, show_name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", show_name.lower()).strip("-") or "job"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return f"{slug}-{stamp}-{uuid.uuid4().hex[:6]}"

    @property
    def status(self) -> StageStatus:
        if any(r.status == StageStatus.FAILED for r in self.stages):
            return StageStatus.FAILED
        if any(r.status == StageStatus.RUNNING for r in self.stages):
            return StageStatus.RUNNING
        if all(r.status in (StageStatus.DONE, StageStatus.SKIPPED) for r in self.stages):
            return StageStatus.DONE
        return StageStatus.PENDING

    def record_for(self, stage: Stage) -> StageRecord:
        for r in self.stages:
            if r.stage == stage:
                return r
        raise KeyError(stage)
