"""Shared fixtures: a synthetic episode video (real ffmpeg) and mock data.

The synthetic video is 40s of testsrc2 with a 440Hz tone that goes silent in
three known windows: 8-12s, 20-24s, 30-34s.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.support import (
    COMMENTARY_RESPONSE,
    DISTINCTIVE_SRT,
    EPISODE_SRT,
    JUNK_SRT,
    MOCK_SEGMENTS,
    SELECTION_RESPONSE,
    SILENCE_WINDOWS,
    VIDEO_DURATION_S,
    ffmpeg_missing,
)

TEST_LEVELS = ("unit", "integration", "e2e")
TESTS_ROOT = Path(__file__).parent


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark tests by directory and reject unclassified test modules."""
    unclassified: list[str] = []
    for item in items:
        relative = item.path.relative_to(TESTS_ROOT)
        level = relative.parts[0]
        if level not in TEST_LEVELS:
            unclassified.append(item.nodeid)
            continue
        item.add_marker(level)
    if unclassified:
        joined = "\n  ".join(unclassified)
        raise pytest.UsageError(
            f"Every test must live under tests/unit, tests/integration, or tests/e2e:\n  {joined}"
        )


def _mkv_with_embedded_srt(video: Path, srt_text: str, dst: Path) -> Path:
    """Remux a video and an SRT into an MKV with one English subtitle stream."""
    srt_path = dst.with_suffix(".srt")
    srt_path.write_text(srt_text, encoding="utf-8")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(video),
            "-i",
            str(srt_path),
            "-map",
            "0",
            "-map",
            "1",
            "-c",
            "copy",
            "-c:s",
            "srt",
            "-metadata:s:s:0",
            "language=eng",
            "-metadata:s:s:0",
            "title=English",
            str(dst),
        ],
        check=True,
        capture_output=True,
    )
    return dst


@pytest.fixture(scope="session")
def distinctive_srt(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("subs") / "distinctive.srt"
    path.write_text(DISTINCTIVE_SRT, encoding="utf-8")
    return path


@pytest.fixture(scope="session")
def synthetic_episode_mkv(synthetic_video: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The synthetic episode as MKV with the episode SRT embedded (English)."""
    return _mkv_with_embedded_srt(
        synthetic_video, EPISODE_SRT, tmp_path_factory.mktemp("mkv") / "episode.mkv"
    )


@pytest.fixture(scope="session")
def junk_subs_mkv(synthetic_video: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """MKV whose embedded English subtitle track yields no usable sentences."""
    return _mkv_with_embedded_srt(
        synthetic_video, JUNK_SRT, tmp_path_factory.mktemp("junkmkv") / "junk.mkv"
    )


def _make_synthetic_video(video: Path, *, channel_layout: str) -> Path:
    enable_expr = "+".join(f"between(t,{a:.0f},{b:.0f})" for a, b in SILENCE_WINDOWS)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=duration={VIDEO_DURATION_S:.0f}:size=640x360:rate=25",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=48000:duration={VIDEO_DURATION_S:.0f}",
            "-af",
            f"volume=0:enable='{enable_expr}',aformat=channel_layouts={channel_layout}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
        capture_output=True,
    )
    return video


@pytest.fixture(scope="session")
def synthetic_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if ffmpeg_missing:
        pytest.skip("ffmpeg not available")
    tmp = tmp_path_factory.mktemp("media")
    return _make_synthetic_video(tmp / "episode.mp4", channel_layout="mono")


@pytest.fixture(scope="session")
def silent_video_51(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A short silent 5.1 source — the awkward layout real releases ship."""
    if ffmpeg_missing:
        pytest.skip("ffmpeg not available")
    tmp = tmp_path_factory.mktemp("media51")
    output = tmp / "episode_51.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:duration=4:size=160x90:rate=25",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=channel_layout=5.1:sample_rate=48000",
            "-t",
            "4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(output),
        ],
        check=True,
        capture_output=True,
    )
    return output


@pytest.fixture()
def mock_stt_options() -> dict:
    return {"segments": [s.model_dump(mode="json") for s in MOCK_SEGMENTS]}


@pytest.fixture()
def mock_llm_options() -> dict:
    return {"responses": [SELECTION_RESPONSE, COMMENTARY_RESPONSE]}
