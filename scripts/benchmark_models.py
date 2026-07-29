"""Smoke-test + benchmark the local inference models.

Runs the real chain end to end at small scale: Chatterbox Turbo synthesizes
a narration line, then faster-whisper distil-large-v3 (int8) transcribes the
result. Prints load times, run times, and real-time factors (RTF = seconds of
compute per second of audio; below 1.0 is faster than real time), plus the
transcript so quality can be checked against the input text.

Usage:
    uv run scripts/benchmark_models.py                # GPU (default)
    uv run scripts/benchmark_models.py --device cpu   # CPU

Requires:
    uv sync --extra gpu  (or --extra cpu)
    uv run scripts/download_models.py
"""

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STT_DIR = ROOT / "models" / "faster-distil-whisper-large-v3"
TTS_DIR = ROOT / "models" / "chatterbox-turbo"
OUT_WAV = ROOT / "runs" / "benchmark" / "tts_output.wav"

TEXT = (
    "And just like that, the whole plan falls apart. "
    "But the real story is what happens in the very next scene."
)


def bench_tts(device: str) -> Path:
    import torchaudio
    from chatterbox.tts_turbo import ChatterboxTurboTTS

    start = time.monotonic()
    model = ChatterboxTurboTTS.from_local(str(TTS_DIR), device=device)
    load_s = time.monotonic() - start

    start = time.monotonic()
    wav = model.generate(TEXT)
    gen_s = time.monotonic() - start

    OUT_WAV.parent.mkdir(parents=True, exist_ok=True)
    torchaudio.save(str(OUT_WAV), wav.cpu(), model.sr)

    duration = wav.shape[-1] / model.sr
    print(
        f"[tts] load {load_s:.1f}s | {duration:.1f}s of audio in {gen_s:.1f}s "
        f"(RTF {gen_s / duration:.2f})"
    )
    print(f"[tts] saved: {OUT_WAV}")
    return OUT_WAV


def bench_stt(wav: Path, device: str) -> None:
    from faster_whisper import WhisperModel

    start = time.monotonic()
    model = WhisperModel(str(STT_DIR), device=device, compute_type="int8")
    load_s = time.monotonic() - start

    start = time.monotonic()
    segments, info = model.transcribe(str(wav), language="en", word_timestamps=True)
    heard = " ".join(s.text.strip() for s in segments)
    run_s = time.monotonic() - start

    print(
        f"[stt] load {load_s:.1f}s | {info.duration:.1f}s of audio in {run_s:.1f}s "
        f"(RTF {run_s / info.duration:.2f})"
    )
    print(f"[stt] said:  {TEXT}")
    print(f"[stt] heard: {heard}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark local inference models")
    parser.add_argument(
        "--device", choices=("cpu", "gpu"), default="gpu", help="Device to run on (default: gpu)"
    )
    args = parser.parse_args()
    device = "cuda" if args.device == "gpu" else "cpu"

    missing = [p for p in (STT_DIR, TTS_DIR) if not p.is_dir()]
    if missing:
        for p in missing:
            print(f"missing: {p}")
        sys.exit("Models not downloaded — run: uv run scripts/download_models.py")

    print(f"device: {device}")
    print(f"benchmark text: {TEXT}")
    print("(first run includes JIT/warmup — re-run for warm numbers)")
    wav = bench_tts(device)
    bench_stt(wav, device)


if __name__ == "__main__":
    main()
