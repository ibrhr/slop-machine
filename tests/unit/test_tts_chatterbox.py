"""Chatterbox TTS provider contract.

Spec under test:
- synthesize() writes the wav to out_path and reports the true audio
  duration (samples / model sample rate) — placement depends on it.
- Voice: the model's built-in voice is used by default; the
  ``reference_audio`` option switches to cloning (sent as audio_prompt_path).
- Configuration errors are actionable: unknown options, a missing model dir
  (names the download command), a missing reference_audio file.
- Without the inference packages installed, construction fails actionably.
- The registry builds the chatterbox provider and rejects unknown names with
  the list of available ones.
"""

import importlib.util
import sys
import types
import wave
from typing import ClassVar

import pytest

from app.config import ProviderSettings
from app.errors import ProviderError
from app.providers.registry import build_tts
from app.providers.tts_chatterbox import ChatterboxTTS

MODEL_SR = 24000
GENERATED_SAMPLES = 36000  # 1.5s at the fake model's sample rate


class FakeWav:
    def __init__(self, samples: int) -> None:
        self.shape = (1, samples)

    def cpu(self) -> "FakeWav":
        return self


class FakeChatterboxTurboTTS:
    instances: ClassVar[list["FakeChatterboxTurboTTS"]] = []

    def __init__(self, model_dir: str, device: str) -> None:
        self.model_dir = model_dir
        self.device = device
        self.sr = MODEL_SR
        self.generate_calls: list[dict] = []
        FakeChatterboxTurboTTS.instances.append(self)

    @classmethod
    def from_local(cls, model_dir: str, device: str) -> "FakeChatterboxTurboTTS":
        return cls(model_dir, device)

    def generate(self, text: str, audio_prompt_path: str | None = None) -> FakeWav:
        self.generate_calls.append({"text": text, "audio_prompt_path": audio_prompt_path})
        return FakeWav(GENERATED_SAMPLES)


def _fake_save(path: str, wav: FakeWav, sample_rate: int) -> None:
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        f.writeframes(b"\x00\x00" * wav.shape[-1])


@pytest.fixture()
def fake_chatterbox(monkeypatch, tmp_path):
    FakeChatterboxTurboTTS.instances.clear()
    tts_turbo = types.ModuleType("chatterbox.tts_turbo")
    tts_turbo.__dict__["ChatterboxTurboTTS"] = FakeChatterboxTurboTTS
    chatterbox = types.ModuleType("chatterbox")
    chatterbox.__dict__["tts_turbo"] = tts_turbo
    monkeypatch.setitem(sys.modules, "chatterbox", chatterbox)
    monkeypatch.setitem(sys.modules, "chatterbox.tts_turbo", tts_turbo)
    torchaudio = types.ModuleType("torchaudio")
    torchaudio.__dict__["save"] = _fake_save
    monkeypatch.setitem(sys.modules, "torchaudio", torchaudio)
    return tmp_path  # model_dir must exist


# ------------------------------------------------------- configuration rules


def test_unknown_option_rejected(fake_chatterbox):
    with pytest.raises(ProviderError, match="invalid chatterbox provider options"):
        ChatterboxTTS.from_options({"model_dir": str(fake_chatterbox), "bogus": 1})


def test_missing_model_dir_fails_actionably(fake_chatterbox):
    with pytest.raises(ProviderError, match=r"download_models\.py tts"):
        ChatterboxTTS(model_dir=str(fake_chatterbox / "nope"))


def test_missing_reference_audio_fails_actionably(fake_chatterbox):
    with pytest.raises(ProviderError, match="reference_audio not found"):
        ChatterboxTTS(model_dir=str(fake_chatterbox), reference_audio="no/such.wav")


chatterbox_installed = importlib.util.find_spec("chatterbox") is not None


@pytest.mark.skipif(chatterbox_installed, reason="only meaningful without inference packages")
def test_missing_inference_packages_fails_actionably():
    with pytest.raises(ProviderError, match=r"uv sync --extra gpu"):
        ChatterboxTTS(model_dir=".")


# ------------------------------------------------------------- synthesize


def test_synthesize_writes_wav_and_reports_true_duration(fake_chatterbox, tmp_path):
    tts = ChatterboxTTS(model_dir=str(fake_chatterbox))
    out = tmp_path / "nested" / "line.wav"
    result = tts.synthesize("hello narrator", voice="default", out_path=out)
    assert result.path == out
    assert out.is_file()
    assert result.duration_s == pytest.approx(GENERATED_SAMPLES / MODEL_SR, abs=1e-3)


def test_builtin_voice_is_the_default(fake_chatterbox, tmp_path):
    tts = ChatterboxTTS(model_dir=str(fake_chatterbox))
    tts.synthesize("hello", voice="default", out_path=tmp_path / "a.wav")
    call = FakeChatterboxTurboTTS.instances[0].generate_calls[0]
    assert call["audio_prompt_path"] is None


def test_reference_audio_switches_to_voice_cloning(fake_chatterbox, tmp_path):
    ref = tmp_path / "voice.wav"
    ref.touch()
    tts = ChatterboxTTS(model_dir=str(fake_chatterbox), reference_audio=str(ref))
    tts.synthesize("hello", voice="default", out_path=tmp_path / "a.wav")
    call = FakeChatterboxTurboTTS.instances[0].generate_calls[0]
    assert call["audio_prompt_path"] == str(ref)


def test_model_loaded_from_local_dir_on_device(fake_chatterbox):
    ChatterboxTTS(model_dir=str(fake_chatterbox), device="cuda")
    instance = FakeChatterboxTurboTTS.instances[0]
    assert instance.model_dir == str(fake_chatterbox)
    assert instance.device == "cuda"


# --------------------------------------------------------------- registry


def test_registry_builds_chatterbox_provider(fake_chatterbox):
    settings = ProviderSettings(name="chatterbox", options={"model_dir": str(fake_chatterbox)})
    assert isinstance(build_tts(settings, "cpu"), ChatterboxTTS)


def test_registry_rejects_unknown_tts_provider():
    with pytest.raises(ProviderError, match=r"unknown tts provider 'wat'.*chatterbox"):
        build_tts(ProviderSettings(name="wat"), "cpu")
