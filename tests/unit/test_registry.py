"""Provider registry: inference providers require the installed inference stack.

Spec: selecting a real provider without the inference packages installed
must fail with an actionable error — never a bare ImportError. Unknown
provider names are rejected with the list of available ones.
"""

import importlib.util

import pytest

from app.config import ProviderSettings
from app.errors import ProviderError
from app.providers.registry import build_stt

faster_whisper_installed = importlib.util.find_spec("faster_whisper") is not None


@pytest.mark.skipif(
    faster_whisper_installed, reason="only meaningful without inference packages installed"
)
def test_faster_whisper_without_inference_packages_fails_actionably():
    with pytest.raises(ProviderError, match=r"uv sync --extra gpu"):
        build_stt(ProviderSettings(name="faster_whisper"), "cpu")


def test_unknown_stt_provider_rejected():
    with pytest.raises(ProviderError, match="unknown stt provider 'wat'"):
        build_stt(ProviderSettings(name="wat"), "cpu")


def test_mock_stt_builds_without_inference_packages():
    provider = build_stt(ProviderSettings(name="mock", options={"segments": []}), "cpu")
    assert provider is not None
