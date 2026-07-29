# Slop Machine contributor guide

This is the repository-wide contract for humans and agents. Keep it focused on
durable engineering rules. User setup and CLI usage belong in `README.md`;
configuration defaults belong in `app/config.py` and are mirrored by
`config.example.toml`.

## Project at a glance

Slop Machine is a CLI-first, English-only Python application that turns a movie
or TV episode into a short-form highlight video. It uses an LLM to select
scenes, TTS to add short narrative bridges, STT to caption the finished audio,
and ffmpeg to render the result.

Requirements: Python 3.13 or newer and `ffmpeg`/`ffprobe` on `PATH`.

The resumable pipeline is:

```text
probe → extract_audio → detect_silence → transcribe → select_scenes
→ plan_commentary → synthesize → assemble_plan → render_audio
→ transcribe_final → subtitles → render
```

Each stage persists typed artifacts in the job workdir. `app/models/job.py` and
`app/pipeline/stages.py` are the source of truth for stage order and artifacts.

## Working rules

1. Make the smallest change that fully satisfies the request. Do not refactor
   unrelated code.
2. Preserve the existing architecture and style unless the task explicitly
   changes them.
3. Encode new behavior in tests. Before creating or editing any test, read and
   follow `.opencode/skills/testing-doctrine/SKILL.md`.
4. Keep the core install free of inference libraries. STT, LLM, TTS, torch, and
   similar dependencies remain optional and lazily imported.
5. Prefer rules enforced by tests, lint, types, hooks, or CI. Add automated
   enforcement for durable new constraints when practical.
6. Never commit secrets or runtime output, including `.env`, `config.toml`,
   `runs/`, model files, or generated media.
7. Do not bypass failing checks with `--no-verify` or by weakening project
   configuration. Fix the cause or ask before changing a guardrail.

## Architecture

```text
app/
  models/       Pydantic models for persisted artifacts
  media/        ffmpeg integration, parsing, profiles, captions, assembly
  services/     Business logic: selection, commentary, budgeting, placement
  providers/    STT/LLM/TTS protocols, registry, mocks, real implementations
  pipeline/     Stage orchestration, job context, resume behavior
  prompts/      LLM prompt templates
  config.py     Settings and defaults
  cli.py        Typer commands
tests/
  unit/         One first-party component; collaborators are faked
  integration/  Collaboration across components or real boundaries
  e2e/          Complete CLI and pipeline workflows
```

Dependency direction matters:

- Pipeline and services depend on provider protocols, never concrete inference
  SDKs.
- Persisted data uses models from `app/models`; do not pass untyped artifact
  dictionaries through the application.
- Media callers use the typed ffmpeg wrapper; do not assemble shell command
  strings outside it.
- Defaults live only in `app/config.py`. Keep `config.example.toml` synchronized
  without restating default values in tests or other documentation.

## Behavioral invariants

Preserve these unless a task explicitly changes product behavior:

- Transcript precedence is explicit `--subtitles`, then the best embedded text
  stream in the configured language, then STT. Invalid explicit subtitles are
  a hard error; unusable embedded subtitles may fall back to STT.
- Transcript sentences are normalized, chronological, and indexed
  contiguously. Scene timestamps are resolved from validated sentence ranges,
  not accepted from the LLM.
- Scene selection receives the soft duration target but never the hard cap.
  LLM output is validated client-side against its schema and business rules,
  with one corrective retry before `ValidationError`.
- The hard duration cap is enforced downstream by budgeting and verified after
  rendering. At least one scene remains.
- Narration stays attached to scene footage and ducks its audio according to
  placement settings. If it exceeds the available footage, placement may
  freeze a boundary frame and extend that clip; the rendered result must still
  satisfy the hard cap.
- Render final audio first, transcribe that audio for captions, then perform
  exactly one video encode. The rendered AAC audio is stream-copied into the
  final video; do not add intermediate rendered video parts or a concat pass.
- Final captions come from a fresh transcription of `final_audio.m4a`, not the
  source transcript. Known narration text replaces STT words inside narration
  windows.
- Caption events must not cross narration boundaries. Position captions
  relative to the visible picture rather than padded frame space.
- Prompt templates contain one non-empty `===SYSTEM===` section followed by one
  non-empty `===USER===` section. Response schemas live in code, not prompt
  prose.

## Providers and dependencies

- Core dependencies are only runtime essentials. Put inference stacks in the
  mutually exclusive `cpu` or `gpu` extras and development tools in the `dev`
  dependency group.
- Import optional SDKs inside provider construction or methods. A missing extra
  must become an actionable `ProviderError`, not a bare `ImportError`.
- Provider configuration comes from `[providers.<kind>]`; explicit options take
  precedence over `SLOP_*` environment variables. Reject unknown options.
- New providers implement the protocols in `app/providers/base.py`, expose
  `from_options`, and are registered through a lazy import.
- LLM requests keep system instructions, user input, and the named response
  schema separate. Client-side validation remains authoritative regardless of
  endpoint structured-output support.
- STT providers return `STTSegment` values and include word timings when
  available.
- Provider tests use fakes or injected SDK modules. Tests never call real
  inference services or the network.
- Commit `uv.lock` with any dependency change. CI verifies `uv sync --locked`.

## Code conventions

- Type all public interfaces and use Pydantic models for persisted data.
- Use typed errors from `app/errors.py` with actionable messages; do not raise
  bare `Exception`.
- Use `app.logging.get_logger` for library logging and avoid `print`.
- Use `pathlib.Path` for filesystem paths.
- Represent time in seconds as `float` and round to three decimals at artifact
  boundaries.
- Keep application and user-facing text in English.

## Testing and verification

Tests describe requested behavior, not implementation structure. Classify each
test once:

- `tests/unit`: one first-party component with collaborators faked.
- `tests/integration`: components collaborating or a real process/package
  boundary.
- `tests/e2e`: a complete user workflow.

During implementation, run the narrowest relevant tests first. Before handing
off code or test changes, run:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
```

For documentation-only changes, inspect the diff and run any documentation or
repository checks that apply; the full Python suite is not required unless the
documentation reflects changed behavior.

## Definition of done

A change is complete when:

- behavior matches the request and relevant invariants;
- tests cover new or changed behavior at the correct boundary;
- required checks pass;
- optional inference dependencies still do not leak into core imports;
- `README.md`, this guide, configuration examples, and lockfiles are updated
  when their owned information changes; and
- the diff contains no secrets, runtime artifacts, or unrelated edits.
