"""LLM call #1: select the scenes (runs of consecutive sentences) for the
highlights video.

The LLM sees the video metadata, the target runtime (in minutes; the hard cap
is never disclosed — it's enforced downstream by budgeting), and the
transcript as numbered sentences each tagged with its start-end timecode
(``[i] M:SS.t-M:SS.t text``) so it can judge how long any scene will run and
land near the target. It writes a summary of the whole video first (which
grounds its choices), then picks 3-5 scenes, each expressed as an inclusive
[start, end] sentence range. After validation, ranges are resolved against
the transcript to attach the original source-video timestamps.
"""

from __future__ import annotations

import itertools
import json

from pydantic import ValidationError as PydanticValidationError

from app.config import ContentType, SelectionSettings
from app.errors import ValidationError
from app.models.selection import MAX_SUMMARY_WORDS, Scene, SelectionResult
from app.models.transcript import Sentence
from app.providers.base import LLMProvider, LLMResponseSchema
from app.services.common import extract_json_object, llm_json_call
from app.services.prompts import load_prompt

# Property order matters: "summary" first so the model writes it before
# committing to scene choices.
JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "scenes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "integer", "minimum": 0},
                    "end": {"type": "integer", "minimum": 0},
                    "reason": {"type": "string"},
                    "importance": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["start", "end", "reason", "importance"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "scenes"],
    "additionalProperties": False,
}
RESPONSE_SCHEMA = LLMResponseSchema(name="scene_selection", schema=JSON_SCHEMA)


def format_sentences(sentences: list[Sentence]) -> str:
    """Numbered sentences for the prompt, each tagged with its start-end
    timecode so the LLM can gauge a scene's runtime and aim for the target.
    Format: ``[i] M:SS.t-M:SS.t text`` (``H:MM:SS.t`` once an hour-plus)."""
    return "\n".join(
        f"[{s.index}] {_fmt_timecode(s.start)}-{_fmt_timecode(s.end)} {s.text}" for s in sentences
    )


def _fmt_timecode(seconds: float) -> str:
    """Render a source-time position as a ``M:SS.t`` (or ``H:MM:SS.t``) timecode
    at 0.1s resolution. Used in the prompt so the scene-selection LLM can see
    clip length without us exposing raw floats."""
    tenths = round(seconds * 10)
    frac = tenths % 10
    whole_s = tenths // 10
    h, rem = divmod(whole_s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}.{frac}"
    return f"{m}:{s:02d}.{frac}"


def _fmt_minutes(seconds: float) -> str:
    """Render a duration (seconds) as a short human string for the prompt,
    e.g. ``"3 minutes"`` or ``"2.5 minutes"``. Only the soft target is shown
    to the LLM; the hard cap stays a budgeting secret. Combined with the
    per-sentence timecodes, this lets the model land its combined runtime
    near the target."""
    minutes = seconds / 60.0
    if minutes == int(minutes):
        value: int | float = int(minutes)
    else:
        value = round(minutes, 1)
    noun = "minute" if value == 1 else "minutes"
    return f"{value} {noun}"


def build_prompts(
    *,
    show_name: str,
    description: str | None,
    content_type: ContentType,
    sentences: list[Sentence],
    cfg: SelectionSettings,
) -> tuple[str, str]:
    system_tmpl, user_tmpl = load_prompt("scene_selection.md")
    fmt = {
        "show_name": show_name,
        "description": description or "No description provided.",
        "content_type": content_type,
        "sentences": format_sentences(sentences),
        "min_scenes": cfg.min_scenes,
        "max_scenes": cfg.max_scenes,
        "min_scene_sentences": cfg.min_scene_sentences,
        "max_summary_words": MAX_SUMMARY_WORDS,
        "target_duration": _fmt_minutes(cfg.llm_target_duration_s),
    }
    return system_tmpl.format(**fmt), user_tmpl.format(**fmt)


def parse_response(raw: str, *, n_sentences: int, cfg: SelectionSettings) -> SelectionResult:
    """Parse and validate the LLM response. Raises ValidationError."""
    data = extract_json_object(raw)
    try:
        result = SelectionResult.model_validate(data)
    except PydanticValidationError as e:
        raise ValidationError(f"selection failed schema validation: {e}") from e

    n_scenes = len(result.scenes)
    if not (cfg.min_scenes <= n_scenes <= cfg.max_scenes):
        raise ValidationError(
            f"{n_scenes} scenes selected; must be between {cfg.min_scenes} and {cfg.max_scenes}"
        )

    for s in result.scenes:
        if s.start > s.end:
            raise ValidationError(f"scene range [{s.start}, {s.end}] has start > end")
        if s.end >= n_sentences:
            raise ValidationError(
                f"scene range [{s.start}, {s.end}] is out of range; "
                f"the transcript has {n_sentences} sentences (0..{n_sentences - 1})"
            )
        span = s.end - s.start + 1
        if span < cfg.min_scene_sentences:
            raise ValidationError(
                f"scene [{s.start}, {s.end}] spans {span} sentence(s); a scene must "
                f"span at least {cfg.min_scene_sentences} consecutive sentences"
            )

    # Chronological order is a presentational concern; sort a mis-ordered (but
    # otherwise valid) response instead of failing it. Overlaps still fail.
    ordered = sorted(result.scenes, key=lambda s: s.start)
    for prev, nxt in itertools.pairwise(ordered):
        if nxt.start <= prev.end:
            raise ValidationError(
                f"scenes [{prev.start}, {prev.end}] and [{nxt.start}, {nxt.end}] overlap"
            )
    result.scenes = ordered
    return result


def resolve_scenes(result: SelectionResult, sentences: list[Sentence]) -> list[Scene]:
    """Attach source-video timestamps to validated picks: a scene runs from
    the start of its first sentence to the end of its last."""
    by_index = {s.index: s for s in sentences}
    scenes: list[Scene] = []
    for position, pick in enumerate(result.scenes, start=1):
        first = by_index[pick.start]
        last = by_index[pick.end]
        scenes.append(
            Scene(
                position=position,
                start_index=pick.start,
                end_index=pick.end,
                start_s=first.start,
                end_s=last.end,
                reason=pick.reason,
                importance=pick.importance,
            )
        )
    return scenes


def select_scenes(
    llm: LLMProvider,
    *,
    show_name: str,
    description: str | None,
    content_type: ContentType,
    sentences: list[Sentence],
    cfg: SelectionSettings,
) -> tuple[SelectionResult, list[Scene]]:
    """Returns the validated LLM payload plus the resolved scenes."""
    if not sentences:
        raise ValidationError("cannot select scenes from an empty transcript")
    system, user = build_prompts(
        show_name=show_name,
        description=description,
        content_type=content_type,
        sentences=sentences,
        cfg=cfg,
    )
    result = llm_json_call(
        llm,
        system=system,
        user=user,
        parse=lambda raw: parse_response(raw, n_sentences=len(sentences), cfg=cfg),
        stage_name="select_scenes",
        response_schema=RESPONSE_SCHEMA,
    )
    return result, resolve_scenes(result, sentences)


def dump_response_example() -> str:  # pragma: no cover - convenience
    return json.dumps(
        {
            "summary": "...",
            "scenes": [{"start": 0, "end": 3, "reason": "...", "importance": 8}],
        },
        indent=2,
    )


__all__ = [
    "build_prompts",
    "dump_response_example",
    "format_sentences",
    "parse_response",
    "resolve_scenes",
    "select_scenes",
]
