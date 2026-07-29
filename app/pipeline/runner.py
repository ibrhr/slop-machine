"""Pipeline runner: stage ordering, resume, timing, failure recording."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from app.errors import JobError
from app.models.job import STAGE_ORDER, Job, Stage, StageStatus
from app.pipeline import stages
from app.pipeline.context import PipelineContext

STAGE_FUNCS: dict[Stage, Callable[[PipelineContext], None]] = {
    Stage.PROBE: stages.stage_probe,
    Stage.EXTRACT_AUDIO: stages.stage_extract_audio,
    Stage.DETECT_SILENCE: stages.stage_detect_silence,
    Stage.TRANSCRIBE: stages.stage_transcribe,
    Stage.SELECT_SCENES: stages.stage_select_scenes,
    Stage.PLAN_COMMENTARY: stages.stage_plan_commentary,
    Stage.SYNTHESIZE: stages.stage_synthesize,
    Stage.ASSEMBLE_PLAN: stages.stage_assemble_plan,
    Stage.RENDER_AUDIO: stages.stage_render_audio,
    Stage.TRANSCRIBE_FINAL: stages.stage_transcribe_final,
    Stage.SUBTITLES: stages.stage_subtitles,
    Stage.RENDER: stages.stage_render,
}


class PipelineRunner:
    def __init__(self, ctx: PipelineContext) -> None:
        self.ctx = ctx

    def run(self, *, from_stage: Stage | None = None, force: bool = False) -> Job:
        ctx = self.ctx
        start_idx = STAGE_ORDER.index(from_stage) if from_stage else 0

        for idx, stage in enumerate(STAGE_ORDER):
            record = ctx.job.record_for(stage)

            if idx < start_idx:
                # Kept from a previous run: artifacts must exist.
                self._require_artifacts(stage)
                if record.status != StageStatus.DONE:
                    record.status = StageStatus.DONE
                continue

            # An explicit --from-stage means "re-run from here onward", even if
            # those stages previously completed (their inputs may have changed).
            must_run = force or (from_stage is not None and idx >= start_idx)
            if must_run or record.status != StageStatus.DONE or not self._artifacts_exist(stage):
                record.status = StageStatus.RUNNING
                record.started_at = datetime.now(UTC)
                record.finished_at = None
                record.error = None
                ctx.save_job()

                ctx.logger.info("=== stage %s: start ===", stage.value)
                try:
                    STAGE_FUNCS[stage](ctx)
                except Exception as e:
                    record.status = StageStatus.FAILED
                    record.finished_at = datetime.now(UTC)
                    record.error = str(e)
                    ctx.save_job()
                    ctx.logger.error("=== stage %s: FAILED: %s ===", stage.value, e)
                    raise

                record.status = StageStatus.DONE
                record.finished_at = datetime.now(UTC)
                ctx.save_job()
                ctx.logger.info(
                    "=== stage %s: done (%.1fs) ===", stage.value, record.duration_s or 0.0
                )
            else:
                ctx.logger.info("=== stage %s: skipped (already done) ===", stage.value)

        ctx.save_job()
        return ctx.job

    def _artifacts_exist(self, stage: Stage) -> bool:
        return all(self.ctx.path(name).exists() for name in stages.STAGE_ARTIFACTS[stage])

    def _require_artifacts(self, stage: Stage) -> None:
        missing = [
            name for name in stages.STAGE_ARTIFACTS[stage] if not self.ctx.path(name).exists()
        ]
        if missing:
            raise JobError(
                f"cannot resume: artifact(s) {missing} for stage {stage.value!r} are missing; "
                f"resume from an earlier stage"
            )
