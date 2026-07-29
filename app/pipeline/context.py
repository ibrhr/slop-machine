"""Pipeline context: everything a stage needs, plus artifact helpers."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from app.config import Settings
from app.media.ffmpeg import FFmpeg
from app.models.job import Job
from app.providers.registry import Providers

T = TypeVar("T", bound=BaseModel)


@dataclass
class PipelineContext:
    job: Job
    settings: Settings
    ffmpeg: FFmpeg
    providers: Providers
    logger: logging.Logger

    def path(self, *parts: str) -> Path:
        return self.job.workdir.joinpath(*parts)

    # ------------------------------------------------------------ artifacts

    def save_model(self, name: str, model: BaseModel) -> None:
        target = self.path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")

    def load_model(self, name: str, cls: type[T]) -> T:
        return cls.model_validate_json(self.path(name).read_text(encoding="utf-8"))

    def save_models(self, name: str, models: Sequence[BaseModel]) -> None:
        target = self.path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = [m.model_dump(mode="json") for m in models]
        target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def load_models(self, name: str, cls: type[T]) -> list[T]:
        payload = json.loads(self.path(name).read_text(encoding="utf-8"))
        return [cls.model_validate(item) for item in payload]

    def save_job(self) -> None:
        self.save_model("job.json", self.job)
