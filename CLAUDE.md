# Slop Machine

This file is the canonical contract for anyone (human or agent) working on this
repository. If you change behavior, structure, commands, or rules mentioned
here, update this file in the same change.

## What this is

Slop Machine turns a movie or TV episode into a short-form highlight video:
an LLM picks the best scenes, a TTS narrator bridges gaps over silent
footage, and short-form captions are burned in. CLI-first, English-only,
Python ≥ 3.13, ffmpeg on PATH.

Pipeline stages (each persists artifacts to the job workdir; runs are resumable):

| # | Stage | Input → Artifact(s) |
|---|-------|---------------------|
| 1 | `probe` | video → `media.json` |
| 2 | `extract_audio` | video → `audio.wav` (16kHz mono) |
| 3 | `detect_silence` | audio → `silences.json` |
| 4 | `transcribe` | subtitles (`--subtitles` file or embedded stream) or audio → `sentences.json` (normalized: stripped, chronological, contiguous indices; one cue = one sentence; STT is the last resort) |
| 5 | `select_scenes` | sentences + metadata → `selection.json` (raw LLM payload) + `scenes.json` (timestamps attached); the LLM is shown per-sentence start-end timecodes and the soft target (minutes), never the hard cap |
| 6 | `plan_commentary` | scenes + summary → `commentary.json` |
| 7 | `synthesize` | commentary → `tts.json` + `tts/*.wav` |
| 8 | `assemble_plan` | everything → `plan.json` (budgeting + overlay layout) |
| 9 | `render_audio` | plan → `final_audio.m4a` (whole timeline, mixed + loudnorm, AAC encoded once; audio only) |
| 10 | `transcribe_final` | `final_audio.m4a` → `final_segments.json` (fresh STT with word timings, never reuses source transcript) |
| 11 | `subtitles` | final transcript → `captions.ass` + `captions.json` |
| 12 | `render` | plan + audio + captions → `output.mp4` + `report.json` (the only video encode) |

**Audio first, then one video encode.** The final video must be transcribed to
caption it, but transcription only needs *audio* — so the timeline's audio is
rendered on its own (seconds), AAC-encoded once, transcribed, turned into
captions, and then the video is encoded exactly once with the captions burned
in and those same AAC packets stream-copied into it. There is no
`final_clean.mp4`, no `parts/`, no concat
demuxer: `render_timeline_audio` and `render_timeline_video` each build one
ffmpeg filter graph covering every scene. What gets captioned is bit-for-bit
what ships.

## The golden rules

1. **Tests follow logic and features, never code.** This is the project's
   defining rule. The full doctrine lives in the project skill
   `.opencode/skills/testing-doctrine/SKILL.md` — load and apply it before
   writing or touching any test. A test that mirrors implementation details
   is slop and must be rewritten.
2. **No inference dependencies in the core.** STT/LLM/TTS libraries are
   optional extras; the default environment installs none of them, and all
   tests pass without them. See *Dependency policy*.
3. **Every rule is enforced by a tool, not by goodwill.** ruff, basedpyright,
   pre-commit hooks, CI. If a check isn't automated, it doesn't exist.
4. **Minimal diffs.** Touch what the task requires. Follow existing style.
   Don't refactor adjacent code "while you're here".
5. **No secrets, no generated files in git.** Never commit `config.toml`,
   `runs/`, `*.mp4`, API keys, or `.env`.
6. **Agents run tests without asking.** During code or test work, run the
   narrowest relevant pytest level while iterating, then run the full
   `uv run pytest -q` suite before finishing. Also run `ruff check`,
   `ruff format --check`, and `basedpyright`.

## Setup & daily commands

```bash
uv sync                          # core + dev tools (NO inference deps)
cp config.example.toml config.toml   # mock providers; works offline
uv run slop run <video> --name "Show"     # run the pipeline (mocks)

uv run pytest -q                 # full test suite (must be green before commit)
uv run pytest -q tests/unit      # one first-party component
uv run pytest -q tests/integration  # component/real-boundary collaboration
uv run pytest -q tests/e2e       # complete input-to-output workflows
uv run ruff check .              # lint
uv run ruff format .             # format (CI enforces --check)
uv run basedpyright              # type check

uv run pre-commit install --hook-type pre-commit --hook-type pre-push   # once per clone
uv run pre-commit run --all-files       # run the commit-stage hooks manually
```

Inference machine setup:

```bash
uv sync --extra gpu                    # CUDA 12.4, ~multi-GB torch wheels
# or: uv sync --extra cpu              # CPU-only, ~200MB torch wheels
uv run scripts/download_models.py      # models into ./models/ (gitignored)
uv run scripts/benchmark_models.py     # verify speed on this machine

export SLOP_LLM_BASE_URL=https://api.deepseek.com
export SLOP_LLM_API_KEY=sk-...
export SLOP_LLM_MODEL=deepseek-chat

# Or use Fish Audio for TTS instead of local chatterbox:
export SLOP_FISH_API_KEY=fish-...
export SLOP_FISH_MODEL=s2.1-pro-free        # default
export SLOP_FISH_REFERENCE_ID=voice-model-id  # optional
```

The CLI defaults to GPU (``--device gpu``) and crashes early if CUDA is
unavailable. Pass ``--device cpu`` to run on CPU. ``SLOP_DEVICE`` overrides.


## Dependency policy

- **Core deps** (`[project.dependencies]`): only what the pipeline needs to run
  (currently: pydantic, typer). Think twice before adding.
- **Inference extras** (`[project.optional-dependencies]`): ``cpu`` and ``gpu``
  are mutually exclusive; each bundles the full inference stack (faster-whisper,
  openai, chatterbox-tts, torch, torchaudio). The ``gpu`` extra routes torch to
  the CUDA 12.4 index; ``cpu`` routes to the CPU index. Keep torch pins in sync
  with chatterbox-tts when bumping it.
- **Dev tools** (`[dependency-groups] dev`): pytest, ruff, pre-commit,
  basedpyright.
- **Lazy imports, always.** An inference package is imported inside the
  provider's ``__init__``/method, never at module level. A missing extra must
  raise ``ProviderError`` with the exact install command
  (``uv sync --extra gpu``), never a bare ``ImportError``.
- ``tests/integration/test_import_hygiene.py`` enforces this: importing every
  ``app.*`` module must not pull inference packages into ``sys.modules``.
- Lockfile: ``uv sync --locked`` runs in CI; commit ``uv.lock`` changes together
  with the ``pyproject.toml`` change that caused them.

## Architecture

```
app/
  models/      pydantic models = the artifacts (transcript, selection,
               commentary, timeline, media, job). artifacts are typed, never dicts.
  media/       ffmpeg wrapper (typed, no shell strings in callers; whole-timeline
               audio/video graphs), silence parsing, SRT parsing, output
               profiles, ASS subtitles, assembler (plan → the two render passes)
  services/    pure-ish business logic: sentences, scene_selection, commentary,
               budgeting, placement, captions, common (LLM JSON call + retry),
               prompts (template loader)
  providers/   base.py (Protocols), mock.py (test doubles), registry.py
               (builds from config), one module per real provider
  pipeline/    context.py (artifact helpers), stages.py, runner.py (resume)
  prompts/     LLM prompt templates (===SYSTEM=== / ===USER=== format)
  cli.py       typer app: run / resume / status / list / plan
tests/
  unit/        one first-party component; collaborators are faked
  integration/ component collaboration and real ffmpeg/import boundaries
  e2e/         complete CLI and pipeline workflows
  conftest.py  shared fixtures, including synthetic media with known silence
  support.py   reusable test data (never import conftest directly)
  pipeline_support.py  shared pipeline setup for integration and e2e tests
examples/      mock fixtures; config.example.toml doubles as offline config
.opencode/skills/  project skills; testing-doctrine is the living test doctrine
```

Data flow invariants:

- Transcript source precedence: `--subtitles` file > embedded text stream
  tagged with `settings.language` (non-SDH preferred) > STT (last resort).
  One subtitle cue = one sentence; cue markup is cleaned (ASS overrides, HTML
  tags, dialogue dashes, leading `[SOUND]` descriptions). An unusable
  `--subtitles` file is a hard error; an unusable embedded stream logs a
  warning and falls back to STT.
- The LLM sees each sentence as `[i] M:SS.t-M:SS.t text` (start-end timecode
  at 0.1s resolution; `H:MM:SS.t` past an hour), so it can size scenes and land
  its combined runtime near the soft target (`llm_target_duration_s`, surfaced
  in minutes). It is **never told the hard cap** (`max_duration_s`) — that's
  budgeting's secret, enforced downstream. Timestamps are still attached *after*
  validation from the sentence list (`resolve_scenes`):
  `start_s = sentences[start].start`, `end_s = sentences[end].end`.
- LLM calls send the system template as a `system` message and the rendered
  task/input template as a `user` message. Output shape is a named schema passed
  through the provider contract, not duplicated in the prompt templates. The
  OpenAI provider uses strict `json_schema` Structured Outputs by default;
  compatibility endpoints may explicitly select `json_object`.
- LLM payloads are always validated **client-side** (pydantic + business rules)
  with exactly **one corrective retry**, then `ValidationError`, even when the
  endpoint enforces the JSON Schema server-side.
- Duration policy: `llm_target_duration_s` is a soft target (warning
  band), `max_duration_s` is the hard cap — enforced by budgeting (drops
  lowest-importance scenes; ties → later first; commentary never dropped;
  ≥1 scene always kept) and re-verified by ffprobe after render. Commentary
  adds no duration: it rides on scenes as an overlay.
- Commentary (`after_scene` anchor) overlays the anchored scene, audio muted
  under the TTS: bridges are end-anchored at the scene's cut and extend
  backward as far as needed (`[cut − (tts+pad), cut]`); cold opens are
  start-anchored at scene #1's opening; overlays on one scene stack backward
  from the cut in anchor order. Spillover past the scene's bounds freezes
  the first/last frame (`fallback_used="freeze_frame"`). Silences are not
  consulted — the footage under a narration is always the scene itself.
- The LLM is never duration-aware: commentary lines are capped at
  `commentary.max_words`; prompt rules: match the show's vibe, NO SPOILERS,
  delivery markup (!, ?, …, ALL CAPS).
- The final audio is re-transcribed fresh for captions; the source transcript is
  never reused for subtitles. The one exception is the narration: STT mishears
  our own TTS, and we know those lines exactly, so words falling inside a
  narration window (`AssemblyPlan.narration_spans()`, output time) are replaced
  with the synthesized text spread across the window.
- Audio filter chains normalize every branch to 48 kHz stereo (`_STD_AFORMAT`)
  before any timing filter. Sources are routinely 5.1 and TTS is mono; without
  it ffmpeg negotiates the mix layout from the source and channel-indexed
  filters (`adelay`) miss the channels the narration was upmixed into — the
  narration then plays at t=0 instead of its window. Audio segments are trimmed
  to whole frames (`_frame_align`) so they stay locked to the picture across the
  concat.

## Providers

Protocols in `app/providers/base.py` are the only coupling between pipeline and
inference. Rules for a new provider:

- Constructor takes keyword options from `[providers.x] options` in config;
  `from_options(cls, options)` classmethod; unknown options → `ProviderError`.
- Env-var overrides follow the `SLOP_*` convention (options win over env);
  required settings raise `ProviderError` naming the exact env var.
- Lazy-import the SDK; missing extra → `ProviderError` with install command.
- STT returns `list[STTSegment]` with `words` populated when available (word
  timings are required for quality subtitles).
- Registry maps the provider name via lazy import; unknown names list the
  available providers in the error.
- LLM providers keep system instructions, user input, and the named response
  schema as separate request fields. An OpenAI-compatible endpoint without
  `json_schema` support must opt into `structured_output_mode="json_object"`;
  the provider adds schema guidance for that legacy mode and client validation
  remains authoritative.
- Add tests using a fake SDK injected into `sys.modules` (see
  `tests/unit/test_llm_openai.py`) — never network, never the real SDK in tests.
- API-based providers (`fish_audio`, `openai`) use pure stdlib HTTP or the
  provider's own Python SDK; they never load torch or whisper and add no
  inference dependency to the core.

## Testing

All rules for writing tests live in the project skill
`.opencode/skills/testing-doctrine/SKILL.md` (loaded automatically by opencode
when you work on tests). The one-sentence version: **tests encode the
behavior the user asked for, written from requirements and agreed logic —
never by reading the implementation.** Tests live under exactly one of
`tests/unit`, `tests/integration`, or `tests/e2e`; collection enforces the
classification.

## Guardrails (all enforced)

| Guardrail | Where | What it blocks |
|-----------|-------|----------------|
| `ruff check` | pre-commit, CI | lint errors (E, F, I, UP, B, SIM, RUF) |
| `ruff format --check` | pre-commit (as format), CI | format drift — never hand-format |
| `basedpyright` | pre-commit, CI | type errors (`standard` mode) |
| `pytest -q` | pre-push, CI | behavior regressions |
| `test_import_hygiene.py` | test suite | inference deps leaking into core |
| `uv sync --locked` | CI | lockfile drift |
| `ProviderError` contracts | test suite | bare ImportError / unactionable errors |
| Agent-run `pytest` | agent rule | code or test changes handed off without behavioral verification |

If a hook fails, fix the cause — never `--no-verify`, never amend config to
silence a rule without asking the user first.

## Code style

- Type hints everywhere; pydantic `BaseModel` for anything persisted.
- Errors: raise the typed errors from `app/errors.py` (`ProviderError`,
  `ValidationError`, `JobError`, `BudgetError`, `SubtitlesError`) with
  actionable messages; never bare `Exception`.
- Logging via `app.logging.get_logger`; no `print` in library code.
- `pathlib.Path` for paths; floats for seconds (round to 3 decimals at
  artifact boundaries); English-only strings.
  - **Defaults live in `app/config.py`.** `config.example.toml` mirrors
  every setting at its default value as a self-documenting reference; env
  overrides follow `SLOP_*`.
- Output is vertical short-form by default: `vertical_9_16_blurpad` centre-crops
  `output.crop_width_ratio` of the source width, fits it into the 9:16 frame
  and lays it over a low-resolution blurred background that is upscaled behind
  the full-resolution foreground. The crop is centred — there is no subject
  tracking, so a low ratio drops characters staged at the edges of wide shots.
  `output.fps` defaults to the source rate up to `output.max_fps`; frame-rate
  reduction happens before the expensive visual filters.
- Captions are positioned against the *picture*, not the frame:
  `OutputProfile.picture_box()` gives the letterboxed picture's band and
  `subtitles.v_position` places the baseline within it, so
  captions land on the footage at any crop ratio. Font size is a fraction of
  the frame's short edge so vertical and landscape read the same. A caption
  never spans a narration edge (`build_caption_events(breaks=...)`), or the
  dialogue word the mute chopped in half gets glued onto the narration's
  first caption.
- Prompt templates in `app/prompts/*.md` use `{placeholder}` formatting and
  contain exactly one non-empty `===SYSTEM===` section followed by exactly one
  non-empty `===USER===` section. Response schemas live in code and are sent
  through the LLM provider, not duplicated in prompt prose; prompt content
  rules are covered by tests.

## Definition of done

A change is complete only when **all** of these hold:

1. Behavior matches the user's spec (not the other way around).
2. Tests encode the spec — new/changed rules have new/rewritten tests.
3. `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`,
   and `uv run basedpyright` are all green.
4. No inference dependency leaked into the core (import hygiene test).
5. README / this file updated if the change affects commands, structure, or
   rules — but no default *value* is restated outside `app/config.py`, and no
   test asserts one.
6. Nothing committed that belongs to a running system (`runs/`, `config.toml`,
   media files, secrets).
