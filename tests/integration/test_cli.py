"""CLI command behavior that does not require a complete pipeline run."""

from typer.testing import CliRunner

from app.cli import app

runner = CliRunner()


def test_list_reports_when_no_jobs_exist(tmp_path):
    result = runner.invoke(app, ["list", "--workdir", str(tmp_path / "runs")])

    assert result.exit_code == 0
    assert "no jobs yet" in result.output


def test_status_reports_an_unknown_job(tmp_path):
    result = runner.invoke(app, ["status", "nope", "--workdir", str(tmp_path)])

    assert result.exit_code == 1
    assert "no job found" in result.output
