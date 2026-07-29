"""Settings: TOML config file + ``SLOP_*`` env overrides + explicit CLI overrides.

All values have sane defaults so the pipeline runs with mocks out of the box.
A ``.env`` file in the working directory may supply ``SLOP_*`` values; real
environment variables win over ``.env`` entries.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field


def _load_dotenv(path: Path) -> None:
    """Load KEY=VALUE pairs from ``path`` into ``os.environ``.

    Standard dotenv syntax: blank lines and ``#`` comments are ignored, an
    optional ``export `` prefix is allowed, values may be single- or
    double-quoted. Variables already present in the real environment win.
    """
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key or key in os.environ:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ[key] = value


class PathsSettings(BaseModel):
    workdir_root: Path = Path("runs")
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"


class ProviderSettings(BaseModel):
    name: str = "mock"
    options: dict[str, Any] = Field(default_factory=dict)


class ProvidersSettings(BaseModel):
    stt: ProviderSettings = Field(default_factory=ProviderSettings)
    llm: ProviderSettings = Field(default_factory=ProviderSettings)
    tts: ProviderSettings = Field(default_factory=ProviderSettings)


class SelectionSettings(BaseModel):
    # How many scenes the LLM must pick (a scene = one run of >=
    # min_scene_sentences consecutive sentences).
    min_scenes: int = 3
    max_scenes: int = 8
    # A scene must span at least this many sentences.
    min_scene_sentences: int = 2
    # Soft duration target: over this but under the hard cap = warning, no drops.
    llm_target_duration_s: float = 180.0
    # The absolute hard cap enforced by budgeting and verified after render.
    max_duration_s: float = 480.0


class CommentarySettings(BaseModel):
    max_count: int = 3
    # Hard per-line word cap enforced by validation.
    max_words: int = 60
    # Silent breathing room after each TTS line, before its target scene.
    pad_s: float = 0.3


class SilenceSettings(BaseModel):
    noise_db: float = -35.0
    min_duration_s: float = 1.0


class PlacementSettings(BaseModel):
    # Volume of the scene's own audio under a narration overlay (0 = muted).
    bg_audio_volume: float = 0.0


class OutputSettings(BaseModel):
    # See app/media/profiles.py for the available profiles.
    profile: str = "vertical_9_16_blurpad"
    # Fraction of the source width kept before the picture is fitted into the
    # 9:16 frame (blurpad only); the crop is centred, with no subject tracking.
    crop_width_ratio: float = 0.70
    # None = keep the source frame rate, subject to max_fps.
    fps: float | None = None
    # Short-form platforms re-encode uploads; processing more than 30 fps here
    # adds substantial work for little practical benefit.
    max_fps: float = Field(default=30.0, gt=0)
    # Blurpad computes its intentionally soft background at this fraction of
    # output resolution, then upscales it behind the full-resolution picture.
    blur_render_scale: float = Field(default=0.25, ge=0.1, le=1.0)
    crf: int = 21
    preset: str = "veryfast"
    audio_bitrate_kbps: int = Field(default=128, gt=0)
    loudness_i: float = -16.0
    loudness_tp: float = -1.5
    loudness_lra: float = 11.0


class SubtitlesSettings(BaseModel):
    enabled: bool = True
    font: str = "DejaVu Sans"
    # Font size as a fraction of the frame's SHORT edge, so captions read the
    # same size whether the output is vertical or landscape.
    font_size_ratio: float = 0.075
    # ASS colors in &HAABBGGRR form.
    primary_color: str = "&H00FFFFFF"
    highlight_color: str = "&H0000D7FF"
    outline_color: str = "&H00000000"
    outline: float = 3.5
    shadow: float = 0.0
    # ASS alignment: 2 = bottom-center (honours v_position), 5 = mid-center
    # (centred in the frame; ignores v_position).
    alignment: int = 2
    # Where the caption baseline sits within the *picture*: 0 = its top edge,
    # 1 = its bottom edge.
    v_position: float = 0.78
    # Highlight only the currently-spoken word (per-word dialogue lines).
    highlight_active_word: bool = True
    max_words_per_caption: int = 3
    max_caption_s: float = 2.0
    word_gap_s: float = 0.5
    tail_pad_s: float = 0.15
    # Fail instead of falling back to even-distribution when the STT provider
    # does not return word-level timestamps for the final video.
    require_word_timings: bool = False


class TTSSettings(BaseModel):
    voice: str = "default"


class Settings(BaseModel):
    language: str = "en"
    device: Literal["cpu", "gpu"] = "gpu"
    paths: PathsSettings = Field(default_factory=PathsSettings)
    providers: ProvidersSettings = Field(default_factory=ProvidersSettings)
    selection: SelectionSettings = Field(default_factory=SelectionSettings)
    commentary: CommentarySettings = Field(default_factory=CommentarySettings)
    silence: SilenceSettings = Field(default_factory=SilenceSettings)
    placement: PlacementSettings = Field(default_factory=PlacementSettings)
    output: OutputSettings = Field(default_factory=OutputSettings)
    subtitles: SubtitlesSettings = Field(default_factory=SubtitlesSettings)
    tts: TTSSettings = Field(default_factory=TTSSettings)

    @classmethod
    def load(cls, config_path: Path | None = None) -> Settings:
        """Load settings from TOML (explicit path, else ./config.toml if present),
        then apply SLOP_* environment overrides (a ./.env file may supply them;
        the real environment wins)."""
        _load_dotenv(Path(".env"))
        data: dict[str, Any] = {}
        path = config_path
        if path is None:
            default_path = Path("config.toml")
            if default_path.is_file():
                path = default_path
        if path is not None:
            data = tomllib.loads(path.read_text(encoding="utf-8"))

        settings = cls.model_validate(data)
        settings._apply_env()
        return settings

    def _apply_env(self) -> None:
        env = os.environ
        if v := env.get("SLOP_WORKDIR_ROOT"):
            self.paths.workdir_root = Path(v)
        if v := env.get("SLOP_FFMPEG_BIN"):
            self.paths.ffmpeg_bin = v
        if v := env.get("SLOP_FFPROBE_BIN"):
            self.paths.ffprobe_bin = v
        if (v := env.get("SLOP_DEVICE")) and v in ("cpu", "gpu"):
            self.device = v  # type: ignore[assignment]
        if v := env.get("SLOP_PROFILE"):
            self.output.profile = v


ContentType = Literal["movie", "episode"]
