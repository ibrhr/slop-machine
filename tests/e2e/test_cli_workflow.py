"""End-to-end CLI workflow: run a video, then inspect the completed job."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from app.cli import app
from tests.support import COMMENTARY_RESPONSE, SELECTION_RESPONSE, requires_ffmpeg

pytestmark = requires_ffmpeg

runner = CliRunner()


def _write_config(tmp_path: Path, mock_stt_options: dict) -> Path:
    seg_file = tmp_path / "segments.json"
    seg_file.write_text(json.dumps(mock_stt_options["segments"]))
    sel_file = tmp_path / "selection.json"
    sel_file.write_text(SELECTION_RESPONSE)
    com_file = tmp_path / "commentary.json"
    com_file.write_text(COMMENTARY_RESPONSE)

    config = tmp_path / "config.toml"
    config.write_text(
        f"""
[paths]
workdir_root = "{(tmp_path / "runs").as_posix()}"

[providers.stt]
name = "mock"
options = {{ segments_file = "{seg_file.as_posix()}" }}

[providers.llm]
name = "mock"
options = {{ response_files = ["{sel_file.as_posix()}", "{com_file.as_posix()}"] }}

[output]
profile = "preserve"
fps = 5.0
preset = "ultrafast"
crf = 23
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return config


def test_run_then_status_plan_and_list(
    synthetic_video, distinctive_srt, tmp_path, mock_stt_options
):
    config = _write_config(tmp_path, mock_stt_options)

    result = runner.invoke(
        app,
        [
            "run",
            str(synthetic_video),
            "--name",
            "CLI Show",
            "--description",
            "cli test",
            "--subtitles",
            str(distinctive_srt),
            "--config",
            str(config),
        ],
    )
    assert result.exit_code == 0, result.output

    jobs = [p for p in (tmp_path / "runs").iterdir() if p.is_dir()]
    assert len(jobs) == 1
    job_id = jobs[0].name
    assert (jobs[0] / "output.mp4").is_file()
    job_json = json.loads((jobs[0] / "job.json").read_text())
    assert job_json["subtitles_path"] == str(distinctive_srt.resolve())
    sentences = json.loads((jobs[0] / "sentences.json").read_text())
    assert [sentence["text"] for sentence in sentences] == [
        f"File cue {word}." for word in ("one", "two", "three", "four", "five", "six")
    ]

    workdir = str(tmp_path / "runs")

    result = runner.invoke(app, ["status", job_id, "--workdir", workdir])
    assert result.exit_code == 0, result.output
    assert "done" in result.output
    assert "subtitles" in result.output

    result = runner.invoke(app, ["plan", job_id, "--workdir", workdir])
    assert result.exit_code == 0, result.output
    assert "scene" in result.output
    assert "commentary" in result.output

    result = runner.invoke(app, ["list", "--workdir", workdir])
    assert result.exit_code == 0
    assert job_id in result.output

    # Id-prefix lookup works.
    result = runner.invoke(app, ["status", job_id[:12], "--workdir", workdir])
    assert result.exit_code == 0
