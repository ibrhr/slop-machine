"""Build providers from settings.

Real inference providers are imported lazily so the core app and test
suite run without the inference stack installed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.config import ProviderSettings, Settings
from app.device import verify_device
from app.errors import ProviderError
from app.providers.base import LLMProvider, STTProvider, TTSProvider
from app.providers.mock import MockLLM, MockSTT, MockTTS


def _device_str(device: Literal["cpu", "gpu"]) -> str:
    return "cuda" if device == "gpu" else "cpu"


@dataclass
class Providers:
    stt: STTProvider
    llm: LLMProvider
    tts: TTSProvider


def build_stt(cfg: ProviderSettings, device: Literal["cpu", "gpu"]) -> STTProvider:
    if cfg.name == "mock":
        return MockSTT.from_options(cfg.options)
    if cfg.name == "faster_whisper":
        verify_device(device)
        from app.providers.stt_faster_whisper import FasterWhisperSTT

        options = dict(cfg.options)
        options.setdefault("device", _device_str(device))
        return FasterWhisperSTT.from_options(options)
    raise ProviderError(f"unknown stt provider {cfg.name!r}. Available: 'mock', 'faster_whisper'.")


def build_llm(cfg: ProviderSettings) -> LLMProvider:
    if cfg.name == "mock":
        return MockLLM.from_options(cfg.options)
    if cfg.name == "openai":
        from app.providers.llm_openai import OpenAILLM

        return OpenAILLM.from_options(cfg.options)
    raise ProviderError(f"unknown llm provider {cfg.name!r}. Available: 'mock', 'openai'.")


def build_tts(cfg: ProviderSettings, device: Literal["cpu", "gpu"]) -> TTSProvider:
    if cfg.name == "mock":
        return MockTTS.from_options(cfg.options)
    if cfg.name == "chatterbox":
        verify_device(device)
        from app.providers.tts_chatterbox import ChatterboxTTS

        options = dict(cfg.options)
        options.setdefault("device", _device_str(device))
        return ChatterboxTTS.from_options(options)
    if cfg.name == "fish_audio":
        from app.providers.tts_fish_audio import FishAudioTTS

        return FishAudioTTS.from_options(cfg.options)
    raise ProviderError(
        f"unknown tts provider {cfg.name!r}. Available: 'mock', 'chatterbox', 'fish_audio'."
    )


def build_providers(settings: Settings) -> Providers:
    device = settings.device
    return Providers(
        stt=build_stt(settings.providers.stt, device),
        llm=build_llm(settings.providers.llm),
        tts=build_tts(settings.providers.tts, device),
    )
