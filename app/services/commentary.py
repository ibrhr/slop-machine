"""LLM call #2: write 0..3 narrative-bridge commentaries between scenes."""

from __future__ import annotations

from pydantic import ValidationError as PydanticValidationError

from app.config import CommentarySettings, ContentType
from app.errors import ValidationError
from app.models.commentary import CommentaryPlan
from app.models.selection import Scene
from app.models.transcript import Sentence
from app.providers.base import LLMProvider, LLMResponseSchema
from app.services.common import extract_json_object, llm_json_call
from app.services.prompts import load_prompt

JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "commentaries": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "after_scene": {"type": "integer", "minimum": 0},
                    "text": {"type": "string"},
                },
                "required": ["after_scene", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["commentaries"],
    "additionalProperties": False,
}
RESPONSE_SCHEMA = LLMResponseSchema(name="commentary_plan", schema=JSON_SCHEMA)


def format_scenes(scenes: list[Scene], sentences: list[Sentence]) -> str:
    by_index = {s.index: s for s in sentences}
    lines = []
    for scene in scenes:
        text = " ".join(by_index[i].text for i in range(scene.start_index, scene.end_index + 1))
        lines.append(
            f"Scene #{scene.position} (sentences {scene.start_index}-{scene.end_index}):\n"
            f"  text: {text}\n"
            f"  why it was picked: {scene.reason}"
        )
    return "\n".join(lines)


def build_prompts(
    *,
    show_name: str,
    content_type: ContentType,
    summary: str,
    scenes: list[Scene],
    sentences: list[Sentence],
    cfg: CommentarySettings,
) -> tuple[str, str]:
    system_tmpl, user_tmpl = load_prompt("commentary.md")
    fmt = {
        "show_name": show_name,
        "content_type": content_type,
        "summary": summary,
        "scenes": format_scenes(scenes, sentences),
        "max_count": cfg.max_count,
        "max_words": cfg.max_words,
        "n_scenes": len(scenes),
        "n_scenes_minus_one": len(scenes) - 1,
    }
    return system_tmpl.format(**fmt), user_tmpl.format(**fmt)


def parse_response(raw: str, *, n_scenes: int, cfg: CommentarySettings) -> CommentaryPlan:
    """Parse and validate the LLM response. Raises ValidationError."""
    data = extract_json_object(raw)
    try:
        plan = CommentaryPlan.model_validate(data)
    except PydanticValidationError as e:
        raise ValidationError(f"commentary plan failed schema validation: {e}") from e

    if len(plan.commentaries) > cfg.max_count:
        raise ValidationError(
            f"{len(plan.commentaries)} commentaries returned; max is {cfg.max_count}"
        )

    seen_anchors: set[int] = set()
    for c in plan.commentaries:
        max_anchor = n_scenes - 1
        if c.after_scene > max_anchor:
            raise ValidationError(
                f"after_scene {c.after_scene} out of range (0..{max_anchor}); "
                "every commentary must lead into a scene"
            )
        if c.after_scene in seen_anchors:
            raise ValidationError(f"duplicate commentary anchored after scene {c.after_scene}")
        seen_anchors.add(c.after_scene)
        words = len(c.text.split())
        if words > cfg.max_words:
            raise ValidationError(f"commentary is {words} words; max is {cfg.max_words}")
        if not c.text.strip():
            raise ValidationError("commentary text is empty")

    plan.commentaries.sort(key=lambda c: c.after_scene)
    return plan


def plan_commentary(
    llm: LLMProvider,
    *,
    show_name: str,
    content_type: ContentType,
    summary: str,
    scenes: list[Scene],
    sentences: list[Sentence],
    cfg: CommentarySettings,
) -> CommentaryPlan:
    system, user = build_prompts(
        show_name=show_name,
        content_type=content_type,
        summary=summary,
        scenes=scenes,
        sentences=sentences,
        cfg=cfg,
    )
    n_scenes = len(scenes)
    return llm_json_call(
        llm,
        system=system,
        user=user,
        parse=lambda raw: parse_response(raw, n_scenes=n_scenes, cfg=cfg),
        stage_name="plan_commentary",
        response_schema=RESPONSE_SCHEMA,
    )
