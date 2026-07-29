"""Typed, subprocess-based ffmpeg/ffprobe wrapper.

All invocations use argument lists (never a shell). Failures raise
:class:`FFmpegError` carrying the argv and the tail of stderr.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.errors import FFmpegError
from app.logging import get_logger
from app.media.profiles import OutputProfile
from app.media.silence import parse_silencedetect
from app.models.media import MediaInfo, SilenceInterval, SubtitleStream

logger = get_logger("ffmpeg")

_STD_SAMPLE_RATE = 48000
_STD_CHANNELS = 2
_AUDIO_SAMPLE_RATE_STT = 16000

# Every audio branch is forced to the output format before any timing filter.
# Sources are commonly 5.1 and TTS is mono; without this, ffmpeg negotiates the
# mix layout from the source and channel-indexed filters (adelay) silently miss
# the channels the narration was upmixed into.
_STD_AFORMAT = f"aformat=sample_rates={_STD_SAMPLE_RATE}:channel_layouts=stereo"


@dataclass(frozen=True)
class TimelineSegment:
    """One scene of the final timeline, in source time.

    ``lead``/``trail`` are the freeze-frame extensions a narration spilling
    outside ``[start, end]`` needs; ``overlays`` are ``(tts_path,
    overlay_start, overlay_end)`` triples, also in source time.
    """

    start: float
    end: float
    lead: float = 0.0
    trail: float = 0.0
    overlays: tuple[tuple[Path, float, float], ...] = ()

    @property
    def scene_duration(self) -> float:
        return self.end - self.start

    @property
    def part_duration(self) -> float:
        return self.lead + self.scene_duration + self.trail


def _frame_align(duration: float, fps: float) -> float:
    """Round a duration up to a whole frame.

    The video of a segment is quantized to the frame grid by the ``fps``
    filter; trimming its audio to the same grid keeps the two streams locked
    across a concat instead of drifting a fraction of a frame per scene.
    """
    return math.ceil(duration * fps - 1e-6) / fps


def _stderr_tail(stderr: str, *, lines: int = 25) -> str:
    return "\n".join(stderr.splitlines()[-lines:])


class FFmpeg:
    def __init__(self, ffmpeg_bin: str = "ffmpeg", ffprobe_bin: str = "ffprobe") -> None:
        if shutil.which(ffmpeg_bin) is None:
            raise FFmpegError(
                f"ffmpeg binary not found: {ffmpeg_bin!r}. "
                "Install ffmpeg or set paths.ffmpeg_bin in the config."
            )
        if shutil.which(ffprobe_bin) is None:
            raise FFmpegError(
                f"ffprobe binary not found: {ffprobe_bin!r}. "
                "Install ffmpeg or set paths.ffprobe_bin in the config."
            )
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin

    # ------------------------------------------------------------------ core

    def _run(self, argv: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        logger.debug("exec: %s", " ".join(argv))
        proc = subprocess.run(argv, capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise FFmpegError(
                f"command failed: {argv[0]}",
                argv=argv,
                stderr_tail=_stderr_tail(proc.stderr),
                returncode=proc.returncode,
            )
        return proc

    # ----------------------------------------------------------------- probe

    def probe(self, path: Path) -> MediaInfo:
        proc = self._run(
            [
                self.ffprobe_bin,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(path),
            ]
        )
        data = json.loads(proc.stdout)
        streams = data.get("streams", [])
        vstreams = [s for s in streams if s.get("codec_type") == "video"]
        astreams = [s for s in streams if s.get("codec_type") == "audio"]
        sstreams = [s for s in streams if s.get("codec_type") == "subtitle"]

        fps: float | None = None
        if vstreams:
            rate = vstreams[0].get("avg_frame_rate", "0/0")
            num, _, den = rate.partition("/")
            try:
                if float(den) > 0:
                    fps = round(float(num) / float(den), 3)
            except (TypeError, ValueError):
                fps = None

        duration = data.get("format", {}).get("duration")
        if duration is None:
            raise FFmpegError(f"could not determine duration of {path}")

        return MediaInfo(
            duration_s=float(duration),
            has_video=bool(vstreams),
            has_audio=bool(astreams),
            width=vstreams[0].get("width") if vstreams else None,
            height=vstreams[0].get("height") if vstreams else None,
            fps=fps,
            subtitle_streams=[
                SubtitleStream(
                    index=s["index"],
                    codec=s.get("codec_name", "unknown"),
                    language=s.get("tags", {}).get("language"),
                    title=s.get("tags", {}).get("title"),
                )
                for s in sstreams
            ],
        )

    # ----------------------------------------------------------------- audio

    def extract_audio(
        self, src: Path, dst: Path, *, sample_rate: int = _AUDIO_SAMPLE_RATE_STT
    ) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                "-i",
                str(src),
                "-vn",
                "-ac",
                "1",
                "-ar",
                str(sample_rate),
                "-c:a",
                "pcm_s16le",
                str(dst),
            ]
        )
        return dst

    def detect_silence(
        self, audio: Path, *, noise_db: float, min_duration_s: float, total_duration_s: float
    ) -> list[SilenceInterval]:
        proc = self._run(
            [
                self.ffmpeg_bin,
                "-hide_banner",
                "-nostats",
                "-i",
                str(audio),
                "-af",
                f"silencedetect=noise={noise_db}dB:d={min_duration_s}",
                "-f",
                "null",
                "-",
            ]
        )
        return parse_silencedetect(proc.stderr, total_duration=total_duration_s)

    # -------------------------------------------------------------- subtitles

    def extract_subtitles(self, src: Path, dst: Path, *, stream_index: int | None = None) -> Path:
        """Extract/convert subtitles to SRT.

        ``stream_index`` selects an embedded stream of ``src`` (absolute
        index, e.g. from :meth:`probe`); omit it when ``src`` is itself a
        subtitles file (any format ffmpeg reads: srt, ass, vtt, ...).
        """
        dst.parent.mkdir(parents=True, exist_ok=True)
        argv = [self.ffmpeg_bin, "-y", "-i", str(src)]
        if stream_index is not None:
            argv += ["-map", f"0:{stream_index}"]
        argv += ["-c:s", "srt", str(dst)]
        self._run(argv)
        return dst

    # -------------------------------------------------------------- timeline

    def _segment_inputs(self, src: Path, segments: list[TimelineSegment]) -> list[str]:
        inputs: list[str] = []
        for seg in segments:
            if seg.scene_duration <= 0:
                raise FFmpegError(f"invalid scene range: start={seg.start} end={seg.end}")
            inputs += ["-ss", f"{seg.start:.3f}", "-t", f"{seg.scene_duration:.3f}", "-i", str(src)]
        return inputs

    def render_timeline_audio(
        self,
        src: Path,
        segments: list[TimelineSegment],
        dst: Path,
        *,
        fps: float,
        bg_audio_volume: float,
        loudness_i: float,
        loudness_tp: float,
        loudness_lra: float,
        audio_bitrate_kbps: int,
    ) -> Path:
        """Render the finished audio of the whole timeline to AAC.

        Each scene's audio is dipped to ``bg_audio_volume``
        under its narrations, the narrations are mixed in at their windows,
        the scenes are concatenated and the result is loudness-normalized.
        Audio only — cheap, and the encoded packets are both transcribed for
        captions and copied into the final render.
        """
        if not segments:
            raise FFmpegError("cannot render an empty timeline")

        inputs = self._segment_inputs(src, segments)
        for seg in segments:
            for tts_path, _, _ in seg.overlays:
                inputs += ["-i", str(tts_path)]

        chains: list[str] = []
        scene_labels: list[str] = []
        tts_input = len(segments)

        for i, seg in enumerate(segments):
            # Scene audio: shifted into part time, padded to the full part
            # length, and dipped under each narration window.
            part_duration = _frame_align(seg.part_duration, fps)
            chain = (
                f"[{i}:a]{_STD_AFORMAT},asetpts=PTS-STARTPTS,"
                f"adelay={round(seg.lead * 1000)}:all=1,"
                f"apad=whole_dur={part_duration:.3f},atrim=duration={part_duration:.3f}"
            )
            for _, ov_start, ov_end in seg.overlays:
                ws = seg.lead + (ov_start - seg.start)
                we = seg.lead + (ov_end - seg.start)
                chain += f",volume={bg_audio_volume:.3f}:enable='between(t,{ws:.3f},{we:.3f})'"
            chains.append(chain + f"[s{i}]")

            mixed = [f"[s{i}]"]
            for j, (_, ov_start, _) in enumerate(seg.overlays):
                delay_ms = round((seg.lead + (ov_start - seg.start)) * 1000)
                chains.append(
                    f"[{tts_input}:a]{_STD_AFORMAT},asetpts=PTS-STARTPTS,"
                    f"adelay={delay_ms}:all=1[t{i}_{j}]"
                )
                mixed.append(f"[t{i}_{j}]")
                tts_input += 1
            if len(mixed) > 1:
                chains.append(
                    f"{''.join(mixed)}amix=inputs={len(mixed)}:duration=first:"
                    f"dropout_transition=0:normalize=0[a{i}]"
                )
                scene_labels.append(f"[a{i}]")
            else:
                scene_labels.append(f"[s{i}]")

        chains.append(f"{''.join(scene_labels)}concat=n={len(segments)}:v=0:a=1[acat]")
        timeline_duration = sum(_frame_align(seg.part_duration, fps) for seg in segments)
        chains.append(
            f"[acat]loudnorm=I={loudness_i}:TP={loudness_tp}:LRA={loudness_lra},"
            "asetpts=N/SR/TB,"
            f"apad=whole_dur={timeline_duration:.3f},"
            f"atrim=duration={timeline_duration:.3f}[aout]"
        )

        dst.parent.mkdir(parents=True, exist_ok=True)
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                *inputs,
                "-filter_complex",
                ";".join(chains),
                "-map",
                "[aout]",
                "-c:a",
                "aac",
                "-b:a",
                f"{audio_bitrate_kbps}k",
                "-ar",
                str(_STD_SAMPLE_RATE),
                "-ac",
                str(_STD_CHANNELS),
                str(dst),
            ]
        )
        return dst

    def render_timeline_video(
        self,
        src: Path,
        segments: list[TimelineSegment],
        dst: Path,
        *,
        audio: Path,
        ass_path: Path,
        profile: OutputProfile,
        crf: int,
        preset: str,
    ) -> Path:
        """Render the final video in a single encode: cut, normalize, freeze
        spillover, concatenate, burn captions — with the already-rendered
        ``audio`` muxed in as-is."""
        if not segments:
            raise FFmpegError("cannot render an empty timeline")

        inputs = self._segment_inputs(src, segments)
        audio_input = len(segments)
        inputs += ["-i", str(audio)]

        chains = [
            f"[{i}:v]{profile.video_chain(tag=str(i))},"
            f"tpad=start_duration={seg.lead:.3f}:stop_duration={seg.trail:.3f}:"
            f"start_mode=clone:stop_mode=clone[v{i}]"
            for i, seg in enumerate(segments)
        ]
        labels = "".join(f"[v{i}]" for i in range(len(segments)))
        chains.append(f"{labels}concat=n={len(segments)}:v=1:a=0[vcat]")
        chains.append(f"[vcat]ass={_filter_escape(ass_path)}[vout]")

        dst.parent.mkdir(parents=True, exist_ok=True)
        self._run(
            [
                self.ffmpeg_bin,
                "-y",
                *inputs,
                "-filter_complex",
                ";".join(chains),
                "-map",
                "[vout]",
                "-map",
                f"{audio_input}:a",
                "-c:v",
                "libx264",
                "-crf",
                str(crf),
                "-preset",
                preset,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(dst),
            ]
        )
        return dst


def _filter_escape(path: Path) -> str:
    """Escape a path for use inside an ffmpeg filter argument."""
    s = str(path.resolve())
    s = s.replace("\\", "\\\\")
    s = s.replace(":", "\\:")
    s = s.replace("'", "\\'")
    return s
