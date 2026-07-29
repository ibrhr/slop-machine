"""Integration tests for the ffmpeg wrapper against the synthetic video."""

from __future__ import annotations

import json
import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from app.config import SubtitlesSettings
from app.media.ffmpeg import FFmpeg, TimelineSegment
from app.media.profiles import get_profile
from app.media.subrip import parse_srt
from app.media.subtitles import write_ass
from tests.support import SILENCE_WINDOWS, VIDEO_DURATION_S, requires_ffmpeg

pytestmark = requires_ffmpeg


def _stream_durations(path: Path) -> dict[str, float]:
    """Per-stream durations, straight from ffprobe."""
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,duration",
            "-print_format",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return {s["codec_type"]: float(s["duration"]) for s in json.loads(proc.stdout)["streams"]}


def _audio_packet_hashes(path: Path) -> list[str]:
    """Hashes of the encoded packets, independent of their container."""
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_packets",
            "-show_data_hash",
            "sha256",
            "-show_entries",
            "packet=data_hash",
            "-print_format",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return [packet["data_hash"] for packet in json.loads(proc.stdout)["packets"]]


@pytest.fixture(scope="module")
def ff() -> FFmpeg:
    return FFmpeg()


@pytest.fixture(scope="module")
def audio(ff: FFmpeg, synthetic_video: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("audio") / "audio.wav"
    return ff.extract_audio(synthetic_video, out)


@pytest.fixture(scope="module")
def tts_wav(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("tts") / "tts.wav"
    sample_rate = 16_000
    frames = b"".join(
        struct.pack("<h", round(12_000 * math.sin(2 * math.pi * 440 * i / sample_rate)))
        for i in range(2 * sample_rate)
    )
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(frames)
    return path


def test_probe(ff: FFmpeg, synthetic_video: Path):
    info = ff.probe(synthetic_video)
    assert info.has_video and info.has_audio
    assert info.duration_s == pytest.approx(VIDEO_DURATION_S, abs=0.5)
    assert (info.width, info.height) == (640, 360)
    assert info.fps == pytest.approx(25.0, abs=0.5)


def test_extract_audio(ff: FFmpeg, audio: Path):
    assert audio.is_file()
    with wave.open(str(audio), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getframerate() == 16000


def test_probe_lists_embedded_subtitle_streams(ff: FFmpeg, synthetic_episode_mkv: Path):
    info = ff.probe(synthetic_episode_mkv)
    assert len(info.subtitle_streams) == 1
    stream = info.subtitle_streams[0]
    assert stream.codec == "subrip"
    assert stream.language == "eng"
    assert stream.title == "English"


def test_probe_without_subtitles_reports_no_streams(ff: FFmpeg, synthetic_video: Path):
    assert ff.probe(synthetic_video).subtitle_streams == []


def test_extract_embedded_subtitles(ff: FFmpeg, synthetic_episode_mkv: Path, tmp_path: Path):
    info = ff.probe(synthetic_episode_mkv)
    out = ff.extract_subtitles(
        synthetic_episode_mkv,
        tmp_path / "embedded.srt",
        stream_index=info.subtitle_streams[0].index,
    )
    cues = parse_srt(out.read_text(encoding="utf-8"))
    assert len(cues) == 6
    assert cues[0].text == "The door swings open."
    # Container-level precision: remuxing shifts timestamps by ~a frame.
    assert cues[0].start == pytest.approx(1.0, abs=0.05)


def test_extract_subtitles_converts_external_files(ff: FFmpeg, tmp_path: Path):
    vtt = tmp_path / "in.vtt"
    vtt.write_text("WEBVTT\n\n00:01.000 --> 00:03.000\nHello from vtt.\n", encoding="utf-8")
    out = ff.extract_subtitles(vtt, tmp_path / "out.srt")
    cues = parse_srt(out.read_text(encoding="utf-8"))
    assert [c.text for c in cues] == ["Hello from vtt."]


def test_detect_silence_finds_known_windows(ff: FFmpeg, audio: Path):
    silences = ff.detect_silence(
        audio, noise_db=-50.0, min_duration_s=0.5, total_duration_s=VIDEO_DURATION_S
    )
    assert len(silences) == len(SILENCE_WINDOWS)
    for iv, (expected_start, expected_end) in zip(silences, SILENCE_WINDOWS, strict=True):
        assert iv.start == pytest.approx(expected_start, abs=0.3)
        assert iv.end == pytest.approx(expected_end, abs=0.3)


# Arbitrary but valid loudnorm targets — deliberately not the shipped defaults,
# so these tests keep passing when the defaults are retuned.
LOUDNESS = {"loudness_i": -14.0, "loudness_tp": -1.0, "loudness_lra": 7.0}


def render_audio(ff: FFmpeg, video: Path, segments: list[TimelineSegment], dst: Path) -> Path:
    return ff.render_timeline_audio(
        video,
        segments,
        dst,
        fps=25,
        bg_audio_volume=0.0,
        audio_bitrate_kbps=96,
        **LOUDNESS,
    )


def empty_ass(path: Path) -> Path:
    write_ass([], path, play_res=(640, 360), margin_v=40, cfg=SubtitlesSettings())
    return path


# ------------------------------------------------------------- timeline audio


def test_timeline_audio_runs_as_long_as_its_scenes(ff: FFmpeg, synthetic_video: Path, tmp_path):
    out = render_audio(
        ff,
        synthetic_video,
        [TimelineSegment(start=2.0, end=5.0), TimelineSegment(start=13.0, end=17.0)],
        tmp_path / "audio.m4a",
    )
    assert ff.probe(out).duration_s == pytest.approx(7.0, abs=0.2)


@pytest.mark.parametrize(
    ("source", "start", "end", "overlay_start", "overlay_end"),
    [
        ("synthetic_video", 8.2, 12.0, 10.0, 12.0),
        ("silent_video_51", 0.2, 4.0, 2.0, 4.0),
    ],
)
def test_narration_is_audible_only_in_its_planned_window(
    ff: FFmpeg,
    tts_wav: Path,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    source: str,
    start: float,
    end: float,
    overlay_start: float,
    overlay_end: float,
):
    """The narration plays exactly where placement put it, whatever the source's
    channel layout. The scene is silent, so the only sound in the part is the
    2s narration on its last 2s."""
    video: Path = request.getfixturevalue(source)
    out = render_audio(
        ff,
        video,
        [
            TimelineSegment(
                start=start,
                end=end,
                overlays=((tts_wav, overlay_start, overlay_end),),
            )
        ],
        tmp_path / f"{source}.m4a",
    )
    silences = ff.detect_silence(out, noise_db=-50.0, min_duration_s=0.3, total_duration_s=3.8)
    assert not [iv for iv in silences if iv.start < 3.6 and iv.end > 2.2], (
        f"narration missing from its window [1.8-3.8]; silences={silences}"
    )
    assert [iv for iv in silences if iv.start < 0.2 and iv.end > 1.4], (
        f"footage before the narration window must stay silent; silences={silences}"
    )


def test_narration_plays_in_the_scene_it_is_attached_to(
    ff: FFmpeg, synthetic_video: Path, tts_wav: Path, tmp_path: Path
):
    """With several scenes on the timeline, a narration must land inside its
    own scene — not at the start of the video."""
    out = render_audio(
        ff,
        synthetic_video,
        [
            TimelineSegment(start=8.0, end=12.0),  # silent stretch of the source
            TimelineSegment(start=20.0, end=24.0, overlays=((tts_wav, 22.0, 24.0),)),
        ],
        tmp_path / "two_scenes.m4a",
    )
    silences = ff.detect_silence(out, noise_db=-50.0, min_duration_s=0.3, total_duration_s=8.0)
    # Narration occupies output [6.0, 8.0]: everything before it is silent.
    assert [iv for iv in silences if iv.start < 0.2 and iv.end > 5.5], (
        f"the first scene should be silent throughout; silences={silences}"
    )
    assert not [iv for iv in silences if iv.start < 7.8 and iv.end > 6.2], (
        f"narration missing from the second scene; silences={silences}"
    )


def test_narration_spilling_before_a_scene_extends_the_timeline(
    ff: FFmpeg, synthetic_video: Path, tts_wav: Path, tmp_path: Path
):
    """A narration reaching before its scene freezes the first frame; the extra
    time is part of the output."""
    out = render_audio(
        ff,
        synthetic_video,
        [TimelineSegment(start=4.0, end=7.0, lead=2.3, overlays=((tts_wav, 1.7, 7.0),))],
        tmp_path / "lead.m4a",
    )
    assert ff.probe(out).duration_s == pytest.approx(5.3, abs=0.2)


def test_narration_spilling_past_a_scene_extends_the_timeline(
    ff: FFmpeg, synthetic_video: Path, tts_wav: Path, tmp_path: Path
):
    out = render_audio(
        ff,
        synthetic_video,
        [TimelineSegment(start=2.0, end=7.0, trail=2.3, overlays=((tts_wav, 2.0, 9.3),))],
        tmp_path / "trail.m4a",
    )
    assert ff.probe(out).duration_s == pytest.approx(7.3, abs=0.2)


# ------------------------------------------------------------- timeline video


def test_final_video_carries_the_rendered_audio_track(
    ff: FFmpeg, synthetic_video: Path, tmp_path: Path
):
    """The audio is rendered once and muxed in; the video pass never re-mixes
    it, so what was transcribed for captions is what ships."""
    segments = [TimelineSegment(start=1.0, end=3.0), TimelineSegment(start=13.0, end=17.0)]
    audio = render_audio(ff, synthetic_video, segments, tmp_path / "a.m4a")
    out = ff.render_timeline_video(
        synthetic_video,
        segments,
        tmp_path / "out.mp4",
        audio=audio,
        ass_path=empty_ass(tmp_path / "captions.ass"),
        profile=get_profile("preserve", fps=25),
        crf=23,
        preset="ultrafast",
    )
    info = ff.probe(out)
    assert info.has_video and info.has_audio
    assert info.duration_s == pytest.approx(6.0, abs=0.3)
    audio_packets = _audio_packet_hashes(audio)
    assert audio_packets
    assert _audio_packet_hashes(out) == audio_packets


def test_video_and_audio_stay_in_sync_across_scenes(
    ff: FFmpeg, synthetic_video: Path, tmp_path: Path
):
    """Scene durations that are not whole frames must not drift the audio away
    from the picture as scenes accumulate."""
    segments = [TimelineSegment(start=1.0, end=2.617), TimelineSegment(start=13.0, end=14.983)]
    audio = render_audio(ff, synthetic_video, segments, tmp_path / "sync.m4a")
    out = ff.render_timeline_video(
        synthetic_video,
        segments,
        tmp_path / "sync.mp4",
        audio=audio,
        ass_path=empty_ass(tmp_path / "sync.ass"),
        profile=get_profile("preserve", fps=25),
        crf=23,
        preset="ultrafast",
    )
    streams = _stream_durations(out)
    assert streams["video"] == pytest.approx(streams["audio"], abs=0.041)  # within one frame


def test_vertical_profiles(ff: FFmpeg, synthetic_video: Path, tmp_path: Path):
    """Every profile must survive a multi-scene graph — chains with internal
    labels have to keep them unique per scene."""
    segments = [TimelineSegment(start=0.0, end=0.4), TimelineSegment(start=20.0, end=20.4)]
    audio = render_audio(ff, synthetic_video, segments, tmp_path / "v.m4a")
    for name in ("vertical_9_16", "vertical_9_16_blurpad"):
        out = ff.render_timeline_video(
            synthetic_video,
            segments,
            tmp_path / f"{name}.mp4",
            audio=audio,
            ass_path=empty_ass(tmp_path / "v.ass"),
            profile=get_profile(name, fps=5),
            crf=23,
            preset="ultrafast",
        )
        info = ff.probe(out)
        assert (info.width, info.height) == (1080, 1920)
