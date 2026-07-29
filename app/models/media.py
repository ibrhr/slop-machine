"""Media-related models: probe info and silence intervals."""

from __future__ import annotations

from pydantic import BaseModel


class SubtitleStream(BaseModel):
    """One subtitle stream in the input container, as reported by ffprobe."""

    index: int  # absolute stream index, used for `-map 0:<index>`
    codec: str  # e.g. "subrip", "ass", "hdmv_pgs_subtitle"
    language: str | None = None
    title: str | None = None


class MediaInfo(BaseModel):
    duration_s: float
    has_video: bool
    has_audio: bool
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    subtitle_streams: list[SubtitleStream] = []


class SilenceInterval(BaseModel):
    start: float
    end: float

    @property
    def duration(self) -> float:
        return self.end - self.start

    def overlaps(self, start: float, end: float) -> bool:
        return self.start < end and self.end > start
