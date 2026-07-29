"""Assembly-plan handoff after synthesized commentary durations are known."""

from pathlib import Path

from app.models.commentary import Commentary, CommentaryPlan
from app.models.media import MediaInfo
from app.models.selection import Scene
from app.models.timeline import AssemblyPlan
from app.pipeline.stages import TTSEntry, stage_assemble_plan
from tests.pipeline_support import build_pipeline_context, make_job, make_pipeline_settings
from tests.support import requires_ffmpeg

pytestmark = requires_ffmpeg


def _scene(position: int, start: float, importance: int) -> Scene:
    return Scene(
        position=position,
        start_index=(position - 1) * 2,
        end_index=(position - 1) * 2 + 1,
        start_s=start,
        end_s=start + 10.0,
        reason=f"scene {position}",
        importance=importance,
    )


def test_tts_lead_in_is_included_when_enforcing_the_hard_cap(
    synthetic_video,
    tmp_path,
    mock_stt_options,
    mock_llm_options,
):
    settings = make_pipeline_settings(tmp_path, mock_stt_options, mock_llm_options)
    settings.selection.llm_target_duration_s = 20.0
    settings.selection.max_duration_s = 25.0
    settings.commentary.pad_s = 0.0
    job = make_job(settings, synthetic_video, "commentary-budget")
    ctx = build_pipeline_context(settings, job)
    ctx.save_model(
        "media.json",
        MediaInfo(
            duration_s=100.0,
            width=640,
            height=360,
            fps=25.0,
            has_video=True,
            has_audio=True,
        ),
    )
    ctx.save_models(
        "scenes.json",
        [
            _scene(1, 10.0, 10),
            _scene(2, 30.0, 1),
            _scene(3, 50.0, 9),
        ],
    )
    ctx.save_model(
        "commentary.json",
        CommentaryPlan(commentaries=[Commentary(after_scene=0, text="lead in")]),
    )
    ctx.save_models(
        "tts.json",
        [
            TTSEntry(
                after_scene=0,
                text="lead in",
                path=Path("tts.wav"),
                duration_s=8.0,
            )
        ],
    )

    stage_assemble_plan(ctx)

    plan = ctx.load_model("plan.json", AssemblyPlan)
    assert [scene.position for scene in plan.items] == [1]
    assert [scene.position for scene in plan.dropped_scenes] == [2, 3]
    assert plan.total_duration == 18.0
    assert plan.total_duration <= plan.max_duration
