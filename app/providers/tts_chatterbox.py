"""Chatterbox Turbo TTS provider.

Runs Resemble AI's Chatterbox Turbo locally from a downloaded model
directory (see scripts/download_models.py). The model is loaded once at
construction and reused across calls.

Voice: the model ships a built-in voice (``conds.pt`` in the model dir);
set ``reference_audio`` to a WAV file to clone that voice instead. The
protocol's per-call ``voice`` argument is accepted but unused — voice
selection is a provider-level option.

chatterbox and torchaudio are imported lazily inside __init__ so the rest
of the app (and the test suite) runs without inference packages installed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.device import INSTALL_HINT
from app.errors import ProviderError
from app.providers.base import TTSResult


class ChatterboxTTS:
    """Options (all optional):
    - ``model_dir``: local model directory; fetch it with
      ``uv run scripts/download_models.py tts``
    - ``device``: "cuda" | "cpu" (default "cuda")
    - ``reference_audio``: path to a WAV whose voice is cloned; omit for the
      model's built-in voice
    """

    def __init__(
        self,
        *,
        model_dir: str = "models/chatterbox-turbo",
        device: str = "cuda",
        reference_audio: str | None = None,
    ) -> None:
        try:
            from chatterbox.tts_turbo import ChatterboxTurboTTS
        except ImportError as e:
            raise ProviderError(INSTALL_HINT) from e
        try:
            import torchaudio
        except ImportError as e:
            raise ProviderError(INSTALL_HINT) from e

        model_path = Path(model_dir)
        if not model_path.is_dir():
            raise ProviderError(
                f"chatterbox model dir not found: {model_path}. "
                "Download it: uv run scripts/download_models.py tts"
            )
        if reference_audio is not None and not Path(reference_audio).is_file():
            raise ProviderError(f"chatterbox reference_audio not found: {reference_audio}")

        self._torchaudio = torchaudio
        self._model = ChatterboxTurboTTS.from_local(str(model_path), device=device)
        self._reference_audio = reference_audio

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> ChatterboxTTS:
        try:
            return cls(**options)
        except TypeError as e:
            raise ProviderError(f"invalid chatterbox provider options: {e}") from e

    def synthesize(self, text: str, *, voice: str, out_path: Path) -> TTSResult:
        wav = self._model.generate(text, audio_prompt_path=self._reference_audio)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self._torchaudio.save(str(out_path), wav.cpu(), self._model.sr)
        duration_s = float(wav.shape[-1]) / float(self._model.sr)
        return TTSResult(path=out_path, duration_s=round(duration_s, 3))
