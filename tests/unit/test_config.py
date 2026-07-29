"""Contract: a ``.env`` file in the working directory supplies ``SLOP_*``
values (standard dotenv syntax), and real environment variables win over
``.env`` entries."""

from __future__ import annotations

import os

import pytest

from app.config import Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("SLOP_PROFILE", "SLOP_WORKDIR_ROOT", "SLOP_LLM_MODEL"):
        monkeypatch.delenv(var, raising=False)


def test_dotenv_values_are_applied(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    (tmp_path / ".env").write_text("SLOP_PROFILE=vertical_9_16\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert Settings.load().output.profile == "vertical_9_16"


def test_environment_wins_over_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    (tmp_path / ".env").write_text("SLOP_PROFILE=vertical_9_16\n", encoding="utf-8")
    monkeypatch.setenv("SLOP_PROFILE", "preserve")
    monkeypatch.chdir(tmp_path)
    assert Settings.load().output.profile == "preserve"


def test_dotenv_standard_syntax_is_understood(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    (tmp_path / ".env").write_text(
        "# a comment\n"
        "\n"
        "export SLOP_PROFILE=vertical_9_16\n"
        'SLOP_LLM_MODEL="deepseek-chat"\n'
        "this line has no equals sign\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    settings = Settings.load()
    assert settings.output.profile == "vertical_9_16"
    assert os.environ["SLOP_LLM_MODEL"] == "deepseek-chat"
