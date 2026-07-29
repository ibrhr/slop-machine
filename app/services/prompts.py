"""Load prompt templates from app/prompts (``===SYSTEM===`` / ``===USER===``)."""

from __future__ import annotations

from importlib.resources import files


def load_prompt(name: str) -> tuple[str, str]:
    """Return (system_template, user_template) for the given prompt name."""
    text = files("app").joinpath("prompts", name).read_text(encoding="utf-8")
    system_marker = "===SYSTEM==="
    user_marker = "===USER==="
    if text.count(system_marker) != 1 or text.count(user_marker) != 1:
        raise ValueError(
            f"prompt {name!r} must contain exactly one {system_marker} and one {user_marker}"
        )
    if not text.lstrip().startswith(system_marker):
        raise ValueError(f"prompt {name!r} must start with {system_marker}")
    system_start = text.index(system_marker) + len(system_marker)
    user_start = text.index(user_marker)
    if user_start < system_start:
        raise ValueError(f"prompt {name!r} must place {system_marker} before {user_marker}")
    system = text[system_start:user_start].strip()
    user = text[user_start + len(user_marker) :].strip()
    if not system or not user:
        raise ValueError(f"prompt {name!r} must have non-empty system and user sections")
    return system, user
