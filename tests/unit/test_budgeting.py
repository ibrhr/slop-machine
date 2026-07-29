import pytest

from app.errors import BudgetError
from app.models.timeline import SceneClip
from app.services.budgeting import fit_to_budget, resolve_anchors


def scene(position: int, duration: float, importance: int) -> SceneClip:
    return SceneClip(
        position=position,
        start_index=(position - 1) * 2,
        end_index=(position - 1) * 2 + 1,
        source_start=position * 100.0,
        source_end=position * 100.0 + duration,
        reason=f"r{position}",
        importance=importance,
    )


def test_under_budget_keeps_everything():
    scenes = [scene(1, 30, 5), scene(2, 40, 9)]
    result = fit_to_budget(scenes, llm_target_s=180.0, max_duration_s=240.0)
    assert [s.position for s in result.kept] == [1, 2]
    assert result.dropped == []
    assert result.warnings == []
    assert result.total_duration == 70.0


def test_over_llm_target_but_under_cap_warns_without_dropping():
    scenes = [scene(1, 100, 5), scene(2, 100, 9)]
    result = fit_to_budget(scenes, llm_target_s=180.0, max_duration_s=240.0)
    assert len(result.kept) == 2
    assert result.dropped == []
    assert any("exceeds the LLM target" in w for w in result.warnings)


def test_over_cap_drops_lowest_importance_first():
    scenes = [scene(1, 100, 9), scene(2, 100, 3), scene(3, 100, 7)]
    result = fit_to_budget(scenes, llm_target_s=180.0, max_duration_s=240.0)
    assert [s.position for s in result.kept] == [1, 3]
    assert [s.position for s in result.dropped] == [2]
    assert any("dropped 1 scene" in w for w in result.warnings)


def test_ties_drop_the_later_scene():
    scenes = [scene(1, 100, 5), scene(2, 100, 5), scene(3, 100, 5)]
    result = fit_to_budget(scenes, llm_target_s=180.0, max_duration_s=240.0)
    assert [s.position for s in result.kept] == [1, 2]
    assert [s.position for s in result.dropped] == [3]


def test_single_scene_over_cap_raises():
    scenes = [scene(1, 300, 10)]
    with pytest.raises(BudgetError, match="hard cap"):
        fit_to_budget(scenes, llm_target_s=180.0, max_duration_s=240.0)


def test_empty_scenes_raises():
    with pytest.raises(BudgetError, match="no scenes"):
        fit_to_budget([], llm_target_s=180.0, max_duration_s=240.0)


# ------------------------------------------------------------- anchors


def test_resolve_intro_anchor():
    kept = [scene(1, 10, 5), scene(2, 10, 5)]
    assert resolve_anchors([0], kept) == [1]


def test_resolve_bridge_to_the_next_surviving_scene():
    kept = [scene(1, 10, 5), scene(3, 10, 5)]
    assert resolve_anchors([0, 1, 2], kept) == [1, 3, 3]


def test_resolve_bridge_falls_back_when_every_later_scene_was_dropped():
    kept = [scene(1, 10, 5)]
    assert resolve_anchors([1], kept) == [1]


def test_resolve_anchor_skips_a_dropped_target_scene():
    kept = [scene(1, 10, 5), scene(3, 10, 5)]
    assert resolve_anchors([1], kept) == [3]


def test_resolve_anchors_requires_scenes():
    with pytest.raises(BudgetError):
        resolve_anchors([1], [])
