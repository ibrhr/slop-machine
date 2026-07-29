"""LLM provider contract: generic OpenAI-compatible endpoint.

Spec under test:
- model and api_key are required; they come from provider options or the
  SLOP_LLM_* env vars, with options winning over env. base_url is optional.
- complete() sends a chat completion with system + user messages and returns
  the message content.
- A supplied response schema is sent as a strict, named Structured Output.
  Compatibility endpoints can opt into JSON mode instead.
- temperature is only sent when configured.
- API failures, refusals, incomplete output, and empty responses surface as
  ProviderError.
- Without the inference packages installed, construction fails actionably.
"""

import importlib.util
import sys
import types
from typing import ClassVar

import pytest

from app.config import ProviderSettings
from app.errors import ProviderError
from app.providers.base import LLMResponseSchema
from app.providers.llm_openai import OpenAILLM
from app.providers.registry import build_llm


class FakeOpenAIError(Exception):
    pass


class _FakeCompletions:
    def __init__(self, client: "FakeOpenAI") -> None:
        self._client = client

    def create(self, **kwargs):
        self._client.create_calls.append(kwargs)
        if self._client.fail_with is not None:
            raise self._client.fail_with
        message = types.SimpleNamespace(
            content=self._client.reply,
            refusal=self._client.refusal,
        )
        choice = types.SimpleNamespace(
            message=message,
            finish_reason=self._client.finish_reason,
        )
        return types.SimpleNamespace(choices=[choice])


class FakeOpenAI:
    instances: ClassVar[list["FakeOpenAI"]] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.create_calls: list[dict] = []
        self.reply: str | None = '{"ok": true}'
        self.refusal: str | None = None
        self.finish_reason = "stop"
        self.fail_with: Exception | None = None
        self.chat = types.SimpleNamespace(completions=_FakeCompletions(self))
        FakeOpenAI.instances.append(self)


@pytest.fixture()
def fake_openai(monkeypatch):
    FakeOpenAI.instances.clear()
    module = types.ModuleType("openai")
    module.__dict__["OpenAI"] = FakeOpenAI
    module.__dict__["OpenAIError"] = FakeOpenAIError
    monkeypatch.setitem(sys.modules, "openai", module)
    return module


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in ("SLOP_LLM_BASE_URL", "SLOP_LLM_API_KEY", "SLOP_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)


# ------------------------------------------------------- configuration rules


def test_missing_model_rejected(fake_openai):
    with pytest.raises(ProviderError, match="SLOP_LLM_MODEL"):
        OpenAILLM(api_key="sk-x")


def test_missing_api_key_rejected(fake_openai):
    with pytest.raises(ProviderError, match="SLOP_LLM_API_KEY"):
        OpenAILLM(model="deepseek-chat")


def test_env_supplies_connection_settings(fake_openai, monkeypatch):
    monkeypatch.setenv("SLOP_LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("SLOP_LLM_API_KEY", "sk-env")
    monkeypatch.setenv("SLOP_LLM_MODEL", "deepseek-chat")
    llm = OpenAILLM()
    llm.complete(system="s", user="u")
    client = FakeOpenAI.instances[0]
    assert client.kwargs["api_key"] == "sk-env"
    assert client.kwargs["base_url"] == "https://api.deepseek.com"
    assert client.create_calls[0]["model"] == "deepseek-chat"


def test_options_win_over_env(fake_openai, monkeypatch):
    monkeypatch.setenv("SLOP_LLM_API_KEY", "sk-env")
    monkeypatch.setenv("SLOP_LLM_MODEL", "env-model")
    llm = OpenAILLM(model="option-model", api_key="sk-option", base_url="http://opt.local")
    llm.complete(system="s", user="u")
    client = FakeOpenAI.instances[0]
    assert client.kwargs["api_key"] == "sk-option"
    assert client.kwargs["base_url"] == "http://opt.local"
    assert client.create_calls[0]["model"] == "option-model"


def test_base_url_optional(fake_openai):
    OpenAILLM(model="m", api_key="k")
    assert "base_url" not in FakeOpenAI.instances[0].kwargs


def test_unknown_option_rejected(fake_openai):
    with pytest.raises(ProviderError, match="invalid openai llm provider options"):
        OpenAILLM.from_options({"model": "m", "api_key": "k", "bogus": 1})


def test_unknown_structured_output_mode_rejected(fake_openai):
    with pytest.raises(ProviderError, match="structured_output_mode"):
        OpenAILLM(model="m", api_key="k", structured_output_mode="xml")


# ------------------------------------------------------------- call contract


def test_complete_sends_system_and_user_messages(fake_openai):
    llm = OpenAILLM(model="m", api_key="k")
    reply = llm.complete(system="the system", user="the user")
    assert reply == '{"ok": true}'
    messages = FakeOpenAI.instances[0].create_calls[0]["messages"]
    assert messages == [
        {"role": "system", "content": "the system"},
        {"role": "user", "content": "the user"},
    ]


def test_response_schema_is_sent_as_strict_structured_output(fake_openai):
    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    llm = OpenAILLM(model="m", api_key="k")
    llm.complete(
        system="s",
        user="u",
        response_schema=LLMResponseSchema(name="answer", schema=schema),
    )
    call = FakeOpenAI.instances[0].create_calls[0]
    assert call["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "answer",
            "strict": True,
            "schema": schema,
        },
    }


def test_json_object_mode_keeps_schema_guidance_in_the_user_message(fake_openai):
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    llm = OpenAILLM(
        model="m",
        api_key="k",
        structured_output_mode="json_object",
    )
    llm.complete(
        system="system instructions",
        user="user input",
        response_schema=LLMResponseSchema(name="answer", schema=schema),
    )
    call = FakeOpenAI.instances[0].create_calls[0]
    assert call["response_format"] == {"type": "json_object"}
    assert call["messages"][0] == {
        "role": "system",
        "content": "system instructions",
    }
    assert call["messages"][1]["role"] == "user"
    assert call["messages"][1]["content"].startswith("user input")
    assert '"answer":{"type":"string"}' in call["messages"][1]["content"]


def test_no_schema_means_no_response_format(fake_openai):
    llm = OpenAILLM(model="m", api_key="k")
    llm.complete(system="s", user="u")
    assert "response_format" not in FakeOpenAI.instances[0].create_calls[0]


def test_temperature_only_sent_when_configured(fake_openai):
    OpenAILLM(model="m", api_key="k", temperature=0.3).complete(system="s", user="u")
    OpenAILLM(model="m", api_key="k").complete(system="s", user="u")
    assert FakeOpenAI.instances[0].create_calls[0]["temperature"] == 0.3
    assert "temperature" not in FakeOpenAI.instances[1].create_calls[0]


def test_api_error_surfaces_as_provider_error(fake_openai):
    llm = OpenAILLM(model="m", api_key="k")
    FakeOpenAI.instances[0].fail_with = FakeOpenAIError("rate limited")
    with pytest.raises(ProviderError, match="rate limited"):
        llm.complete(system="s", user="u")


def test_empty_response_surfaces_as_provider_error(fake_openai):
    llm = OpenAILLM(model="m", api_key="k")
    FakeOpenAI.instances[0].reply = None
    with pytest.raises(ProviderError, match="empty response"):
        llm.complete(system="s", user="u")


def test_refusal_surfaces_as_provider_error(fake_openai):
    llm = OpenAILLM(model="m", api_key="k")
    FakeOpenAI.instances[0].reply = None
    FakeOpenAI.instances[0].refusal = "cannot comply"
    with pytest.raises(ProviderError, match="cannot comply"):
        llm.complete(system="s", user="u")


@pytest.mark.parametrize("finish_reason", ["length", "content_filter"])
def test_incomplete_response_surfaces_as_provider_error(fake_openai, finish_reason):
    llm = OpenAILLM(model="m", api_key="k")
    FakeOpenAI.instances[0].finish_reason = finish_reason
    with pytest.raises(ProviderError, match=r"truncated|content filter"):
        llm.complete(system="s", user="u")


# ---------------------------------------------------- extras and the registry


openai_installed = importlib.util.find_spec("openai") is not None


@pytest.mark.skipif(openai_installed, reason="only meaningful without inference packages")
def test_missing_inference_packages_fails_actionably(monkeypatch):
    monkeypatch.setenv("SLOP_LLM_API_KEY", "sk-env")
    monkeypatch.setenv("SLOP_LLM_MODEL", "deepseek-chat")
    with pytest.raises(ProviderError, match=r"uv sync --extra gpu"):
        OpenAILLM()


def test_registry_builds_openai_provider(fake_openai, monkeypatch):
    monkeypatch.setenv("SLOP_LLM_API_KEY", "sk-env")
    monkeypatch.setenv("SLOP_LLM_MODEL", "deepseek-chat")
    provider = build_llm(ProviderSettings(name="openai"))
    assert isinstance(provider, OpenAILLM)


def test_registry_rejects_unknown_llm_provider():
    with pytest.raises(ProviderError, match="unknown llm provider 'wat'"):
        build_llm(ProviderSettings(name="wat"))
