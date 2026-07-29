"""Fish Audio TTS provider contract.

Spec under test:
- synthesize() sends a correct POST request (URL, headers, JSON body) to
  the Fish Audio API and writes the returned WAV to out_path, reporting the
  true audio duration from the frames actually returned, without trusting
  placeholder sizes in streaming WAV headers.
- Voice: the ``reference_id`` option is sent in the JSON body when set;
  when absent the request body only carries text and format.
- Configuration errors are actionable: unknown options, missing API key
  (names the exact env var and config key), HTTP errors from the API are
  wrapped as ProviderError.
- The registry builds the fish_audio provider and rejects unknown names
  with the list of available ones.
"""

import io
import json
import struct
import urllib.error
import urllib.request
import wave

import pytest

from app.config import ProviderSettings
from app.errors import ProviderError
from app.providers.registry import build_tts
from app.providers.tts_fish_audio import FishAudioTTS

SAMPLE_RATE = 44100
DURATION_S = 1.5
N_SAMPLES = int(SAMPLE_RATE * DURATION_S)


def _make_streaming_wav() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(struct.pack(f"<{N_SAMPLES}h", *([0] * N_SAMPLES)))
    audio = bytearray(buf.getvalue())
    # Fish Audio uses these placeholder sizes for streamed WAV responses.
    # They must not be treated as the number of frames actually returned.
    struct.pack_into("<I", audio, 4, 0xFFFFFF24)
    struct.pack_into("<I", audio, 40, 0xFFFFFF00)
    return bytes(audio)


WAV_BYTES = _make_streaming_wav()


def _fake_urlopen_factory(calls: list):
    def fake_urlopen(req, timeout=None):
        calls.append(req)
        return _FakeResponse(200, WAV_BYTES)

    return fake_urlopen


class _FakeResponse:
    def __init__(self, code: int, body: bytes):
        self._code = code
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self) -> bytes:
        return self._body


class _FakeHTTPError(urllib.error.HTTPError):
    """urllib.error.HTTPError so the except block in synthesize() catches it."""

    def __init__(self, code: int, body: str) -> None:
        self._body_bytes = body.encode()
        super().__init__("https://api.fish.audio/v1/tts", code, body, {}, None)  # type: ignore[arg-type]

    def read(self, n: int = -1) -> bytes:
        return self._body_bytes


# ----------------------------------------------- configuration rules


def test_unknown_option_rejected():
    with pytest.raises(ProviderError, match="invalid fish_audio provider options"):
        FishAudioTTS.from_options({"api_key": "k", "bogus": 1})


def test_missing_api_key_fails_actionably(monkeypatch):
    monkeypatch.delenv("SLOP_FISH_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="SLOP_FISH_API_KEY"):
        FishAudioTTS()


# ------------------------------------------------------ synthesize


def test_synthesize_sends_correct_request(monkeypatch, tmp_path):
    monkeypatch.setenv("SLOP_FISH_API_KEY", "sk-test")
    calls: list = []
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_factory(calls))
    tts = FishAudioTTS(api_key="sk-test")
    out = tmp_path / "out.wav"

    tts.synthesize("hello", voice="ignored", out_path=out)

    assert len(calls) == 1
    req = calls[0]
    assert req.full_url == "https://api.fish.audio/v1/tts"
    assert req.get_method() == "POST"
    assert req.get_header("Authorization") == "Bearer sk-test"
    assert req.get_header("Content-type") == "application/json"
    assert req.get_header("Model") == "s2.1-pro-free"
    body = json.loads(req.data)
    assert body == {"text": "hello", "format": "wav"}


def test_synthesize_uses_returned_frames_not_declared_duration(monkeypatch, tmp_path):
    monkeypatch.setenv("SLOP_FISH_API_KEY", "sk-test")
    calls: list = []
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_factory(calls))
    tts = FishAudioTTS(api_key="sk-test")
    out = tmp_path / "nested" / "out.wav"

    result = tts.synthesize("hello narrator", voice="default", out_path=out)

    assert result.path == out
    assert out.is_file()
    assert result.duration_s == pytest.approx(DURATION_S, abs=1e-3)


def test_reference_id_is_sent_when_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("SLOP_FISH_API_KEY", "sk-test")
    calls: list = []
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_factory(calls))
    tts = FishAudioTTS(api_key="sk-test", reference_id="voice-123")
    out = tmp_path / "out.wav"

    tts.synthesize("hello", voice="default", out_path=out)

    body = json.loads(calls[0].data)
    assert body["reference_id"] == "voice-123"


def test_voice_param_is_accepted_and_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("SLOP_FISH_API_KEY", "sk-test")
    calls: list = []
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_factory(calls))
    tts = FishAudioTTS(api_key="sk-test")
    out = tmp_path / "out.wav"

    tts.synthesize("hello", voice="narrator", out_path=out)

    body = json.loads(calls[0].data)
    assert "reference_id" not in body


def test_model_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("SLOP_FISH_API_KEY", "sk-test")
    calls: list = []
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen_factory(calls))
    tts = FishAudioTTS(api_key="sk-test", model="s2-pro")
    out = tmp_path / "out.wav"

    tts.synthesize("hi", voice="default", out_path=out)

    assert calls[0].get_header("Model") == "s2-pro"


def test_http_error_is_wrapped_as_provider_error(monkeypatch, tmp_path):
    monkeypatch.setenv("SLOP_FISH_API_KEY", "sk-test")

    def _fail(req, timeout=None):
        raise _FakeHTTPError(401, '{"error": "unauthorized"}')

    monkeypatch.setattr(urllib.request, "urlopen", _fail)
    tts = FishAudioTTS(api_key="sk-test")

    with pytest.raises(ProviderError, match="Fish Audio API HTTP 401"):
        tts.synthesize("hi", voice="default", out_path=tmp_path / "out.wav")


# --------------------------------------------------------------- registry


def test_registry_builds_fish_audio_provider():
    settings = ProviderSettings(name="fish_audio", options={"api_key": "sk"})
    assert isinstance(build_tts(settings, "cpu"), FishAudioTTS)


def test_registry_rejects_unknown_tts_provider():
    with pytest.raises(ProviderError, match=r"unknown tts provider 'wat'.*fish_audio"):
        build_tts(ProviderSettings(name="wat"), "cpu")
