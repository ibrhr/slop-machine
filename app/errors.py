"""Typed error hierarchy for Slop Machine."""

from __future__ import annotations


class SlopError(Exception):
    """Base class for all Slop Machine errors."""


class FFmpegError(SlopError):
    """An ffmpeg/ffprobe invocation failed or the binaries are unavailable."""

    def __init__(
        self,
        message: str,
        *,
        argv: list[str] | None = None,
        stderr_tail: str | None = None,
        returncode: int | None = None,
    ) -> None:
        super().__init__(message)
        self.argv = argv
        self.stderr_tail = stderr_tail
        self.returncode = returncode

    def __str__(self) -> str:
        base = super().__str__()
        parts = [base]
        if self.returncode is not None:
            parts.append(f"exit code: {self.returncode}")
        if self.stderr_tail:
            parts.append(f"stderr tail:\n{self.stderr_tail}")
        return "\n".join(parts)


class ProviderError(SlopError):
    """A provider (STT/LLM/TTS) failed or is misconfigured."""


class ValidationError(SlopError):
    """LLM (or other) unstructured output failed validation."""


class BudgetError(SlopError):
    """The selected content cannot fit the hard duration cap."""


class SubtitlesError(SlopError):
    """Subtitle generation or burn-in failed."""


class JobError(SlopError):
    """Job/pipeline orchestration failure (missing artifacts, bad resume, ...)."""
