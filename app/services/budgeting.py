"""Fit selected scenes into the duration budget.

Two limits: ``llm_target_s`` (soft, what the LLM planned against) and
``max_duration_s`` (hard cap). Content over the soft target but under the
hard cap passes with a warning; content over the hard cap is trimmed by
dropping the least important scenes (ties: later scenes first). Commentaries
are never dropped. Their synthesized lead-in durations are added after initial
scene budgeting and may require another drop before rendering. At least one
scene is always kept; if that still exceeds the hard cap, BudgetError is
raised.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.errors import BudgetError
from app.models.timeline import SceneClip


@dataclass
class BudgetResult:
    kept: list[SceneClip]
    dropped: list[SceneClip] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    total_duration: float = 0.0

    def refresh_warnings(self, *, llm_target_s: float, max_duration_s: float) -> None:
        """Refresh warnings after TTS lead-ins change the timeline duration."""
        warnings: list[str] = []
        if self.dropped:
            warnings.append(
                f"dropped {len(self.dropped)} scene(s) to fit the "
                f"{max_duration_s:.1f}s hard cap: "
                + ", ".join(
                    f"#{scene.position} (importance {scene.importance})" for scene in self.dropped
                )
            )
        if self.total_duration > llm_target_s:
            warnings.append(
                f"total duration {self.total_duration:.1f}s exceeds the LLM target of "
                f"{llm_target_s:.1f}s (within the {max_duration_s:.1f}s hard cap)"
            )
        self.warnings = warnings


def fit_to_budget(
    scenes: list[SceneClip],
    *,
    llm_target_s: float,
    max_duration_s: float,
) -> BudgetResult:
    if not scenes:
        raise BudgetError("no scenes to fit into the budget")
    if max_duration_s <= 0:
        raise BudgetError(f"max_duration_s must be positive, got {max_duration_s}")

    kept = sorted(scenes, key=lambda s: s.position)
    dropped: list[SceneClip] = []
    total = sum(s.duration for s in kept)

    while total > max_duration_s and len(kept) > 1:
        victim = min(kept, key=lambda s: (s.importance, -s.position))
        kept.remove(victim)
        dropped.append(victim)
        total -= victim.duration

    if total > max_duration_s:
        raise BudgetError(
            f"cannot fit content into {max_duration_s:.1f}s hard cap: "
            f"a single scene alone needs {total:.1f}s"
        )

    result = BudgetResult(kept=kept, dropped=dropped, total_duration=total)
    result.refresh_warnings(llm_target_s=llm_target_s, max_duration_s=max_duration_s)
    return result


def resolve_anchors(after_scenes: list[int], kept: list[SceneClip]) -> list[int]:
    """Resolve each commentary anchor to a surviving scene position.

    Anchor 0 leads into scene #1; anchor k leads from scene #k into scene
    #(k + 1). Resolution therefore prefers the first surviving scene after the
    anchor. If every later scene was dropped, the last kept scene receives the
    lead-in so commentary itself is never dropped.
    """
    if not kept:
        raise BudgetError("cannot resolve commentary anchors with no kept scenes")
    kept_positions = sorted(s.position for s in kept)

    resolved: list[int] = []
    for anchor in after_scenes:
        later = [position for position in kept_positions if position > anchor]
        resolved.append(min(later) if later else max(kept_positions))
    return resolved
