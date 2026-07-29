"""Download the inference models into ./models/ (project-local, resumable).

Usage:
    uv run scripts/download_models.py         # both models
    uv run scripts/download_models.py stt     # faster-whisper only (~1.5 GB)
    uv run scripts/download_models.py tts     # Chatterbox Turbo only (~3 GB)

Requires the inference stack: uv sync --extra gpu  (or --extra cpu for CPU-only)
Interrupted downloads resume where they left off — just re-run the script.
"""

import sys
import time
from pathlib import Path
from typing import NamedTuple

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"


class Model(NamedTuple):
    repo_id: str
    ignore: list[str]
    note: str


MODELS = {
    "stt": Model(
        # Repo IDs must match faster_whisper.utils._MODELS exactly.
        repo_id="Systran/faster-distil-whisper-large-v3",
        ignore=[],
        note="faster-whisper distil-large-v3, English STT (~1.5 GB)",
    ),
    "tts": Model(
        repo_id="ResembleAI/chatterbox-turbo",
        # The non-meanflow decoder (~1 GB); ChatterboxTurboTTS.from_local only
        # loads s3gen_meanflow.safetensors, so don't waste bandwidth on it.
        ignore=["s3gen.safetensors"],
        note="Chatterbox Turbo TTS (~3 GB)",
    ),
}


def main() -> None:
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        sys.exit("huggingface_hub missing — run: uv sync --extra gpu  (or --extra cpu)")

    which = sys.argv[1:] or list(MODELS)
    unknown = set(which) - set(MODELS)
    if unknown:
        choices = ", ".join(MODELS)
        sys.exit(f"Unknown: {', '.join(sorted(unknown))} (choose from: {choices})")

    for name in which:
        model = MODELS[name]
        dest = MODELS_DIR / model.repo_id.split("/")[-1]
        print(f"[{name}] {model.note}\n  repo: {model.repo_id}\n  dest: {dest}")
        start = time.monotonic()
        snapshot_download(
            repo_id=model.repo_id,
            local_dir=dest,
            ignore_patterns=model.ignore,
        )
        size = sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())
        print(f"  done: {size / 1e9:.2f} GB in {time.monotonic() - start:.0f}s\n")

    print("All models ready.")


if __name__ == "__main__":
    main()
