# Slop Machine

Turn a movie or TV episode into a captioned, short-form highlight video.

Slop Machine is an English-only, CLI-first Python application. It finds the
most important scenes with an LLM, adds short TTS narrative bridges, captions
the finished audio, and renders the result with ffmpeg. Every pipeline stage
writes an artifact to disk, so interrupted jobs can resume without starting
over.

> Slop Machine processes media you provide. Make sure you have the rights to
> edit and publish the source material and any voice reference you use.

## Contents

- [What it produces](#what-it-produces)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Provider setup](#provider-setup)
- [CLI guide](#cli-guide)
- [Configuration](#configuration)
- [Output and captions](#output-and-captions)
- [Jobs, artifacts, and recovery](#jobs-artifacts-and-recovery)
- [How the pipeline works](#how-the-pipeline-works)
- [Troubleshooting](#troubleshooting)
- [Development](#development)

## What it produces

Given a source video, Slop Machine:

- obtains a source transcript from explicit subtitles, an embedded subtitle
  stream, or speech-to-text;
- asks an LLM to select coherent scene ranges and optionally write a few short
  narrative bridges;
- synthesizes the bridges and attaches them to the selected footage;
- enforces a hard duration cap while keeping at least one scene;
- renders the complete audio timeline before captioning it;
- transcribes that final audio so captions match what the viewer actually
  hears; and
- performs one video encode, burning in animated ASS captions and stream-copying
  the already rendered AAC audio.

The final video is written to:

```text
runs/<job-id>/output.mp4
```

The same directory contains the assembly plan, report, logs, transcripts, and
other resumable artifacts.

## Requirements

- Python 3.13 or newer
- [uv](https://docs.astral.sh/uv/) for dependency and environment management
- `ffmpeg` and `ffprobe` available on `PATH`
- an ffmpeg build with `libass` support for burned-in captions
- enough free disk space for the source media, job artifacts, and any local
  models
- an NVIDIA CUDA environment only if you choose GPU inference

Check the local tools before setup:

```bash
python --version
uv --version
ffmpeg -version
ffprobe -version
```

## Quick start

### 1. Install the project

Choose exactly one inference extra. The CPU and GPU extras are intentionally
mutually exclusive.

```bash
# NVIDIA GPU
uv sync --extra gpu

# Or CPU-only
uv sync --extra cpu
```

`uv sync` without an extra installs the core application and development tools,
but not the real STT, LLM, or local TTS packages. This lightweight install is
enough for the test suite and deterministic mock-provider workflows.

### 2. Download local models

The standard local setup uses faster-whisper for STT and Chatterbox for TTS:

```bash
uv run scripts/download_models.py
```

Download only one model when needed:

```bash
uv run scripts/download_models.py stt
uv run scripts/download_models.py tts
```

Downloads are project-local under `models/` and can be resumed by rerunning the
same command. If you use Fish Audio for TTS, only the STT model is needed
locally.

An optional smoke test synthesizes a short line and transcribes it:

```bash
uv run scripts/benchmark_models.py
uv run scripts/benchmark_models.py --device cpu
```

### 3. Configure providers

Copy the configuration template:

```bash
cp config.example.toml config.toml
```

For local STT, an OpenAI-compatible LLM endpoint, and local TTS, replace the
provider sections in `config.toml` with:

```toml
[providers.stt]
name = "faster_whisper"
options.model = "models/faster-distil-whisper-large-v3"

[providers.llm]
name = "openai"
# For endpoints that do not support strict JSON Schema:
# options.structured_output_mode = "json_object"

[providers.tts]
name = "chatterbox"
options.model_dir = "models/chatterbox-turbo"
# options.reference_audio = "path/to/voice.wav"
```

Keep credentials out of `config.toml`. Put the LLM connection in a gitignored
`.env` file:

```dotenv
SLOP_LLM_API_KEY=replace-me
SLOP_LLM_MODEL=replace-me
SLOP_LLM_BASE_URL=https://your-openai-compatible-endpoint/v1
```

`SLOP_LLM_BASE_URL` is optional when the OpenAI SDK's default endpoint is the
one you want.

### 4. Run a job

```bash
uv run slop run "/path/to/episode.mkv" \
  --name "Example Show" \
  --description "Season 1, Episode 3" \
  --type episode
```

CPU inference must be selected explicitly:

```bash
uv run slop run "/path/to/episode.mkv" \
  --name "Example Show" \
  --device cpu
```

On success, the command prints the final output path and duration. Use
`--verbose` for more console logging; every job also writes `job.log`.

## Provider setup

Providers implement small STT, LLM, and TTS protocols. Real SDKs are imported
only when their provider is selected, keeping inference packages out of core
imports.

| Kind | Provider name | Runs where | Purpose |
| --- | --- | --- | --- |
| STT | `faster_whisper` | Local CPU or GPU | Source and final-audio transcription |
| LLM | `openai` | Remote API | Any OpenAI-compatible Chat Completions endpoint |
| TTS | `chatterbox` | Local CPU or GPU | Local narration, with optional voice reference |
| TTS | `fish_audio` | Remote API | Hosted narration without a local TTS model |
| Any | `mock` | Offline | Deterministic tests and canned development runs |

STT and LLM mocks require canned responses. They are test doubles, not
automatic replacements for real inference.

### OpenAI-compatible LLM

The LLM provider requires a model and API key. Set them through
`providers.llm.options` or `SLOP_LLM_*` environment variables. Explicit
provider options take precedence.

The provider keeps system instructions, user input, and the named response
schema separate. `json_schema` mode requests strict structured output. If a
compatible endpoint only supports JSON mode, use:

```toml
[providers.llm]
name = "openai"
options.structured_output_mode = "json_object"
```

The application validates the response against the same schema in either mode
and gives invalid scene-selection or commentary output one corrective retry.

### faster-whisper STT

The STT provider accepts either a faster-whisper model name or a local model
directory:

```toml
[providers.stt]
name = "faster_whisper"
options.model = "models/faster-distil-whisper-large-v3"
```

STT is still needed when the source has subtitles: the finished audio is
transcribed again to build accurate final captions.

### Chatterbox TTS

Chatterbox uses its built-in voice unless a WAV reference is supplied:

```toml
[providers.tts]
name = "chatterbox"
options.model_dir = "models/chatterbox-turbo"
# options.reference_audio = "path/to/voice.wav"
```

Voice selection is a provider-level setting for Chatterbox. The `[tts].voice`
value is accepted by the common protocol but does not switch Chatterbox voices.

### Fish Audio TTS

Fish Audio uses the hosted API and does not need a local TTS model:

```toml
[providers.tts]
name = "fish_audio"
# options.reference_id = "voice-model-id"
# options.model = "model-name"
```

Supply credentials through `.env`:

```dotenv
SLOP_FISH_API_KEY=replace-me
# SLOP_FISH_MODEL=replace-me
# SLOP_FISH_REFERENCE_ID=replace-me
```

The model and reference ID are optional. `SLOP_FISH_API_KEY` is required unless
`options.api_key` is set directly.

## CLI guide

Run `uv run slop --help` or `uv run slop <command> --help` for the complete
generated reference.

| Command | Purpose |
| --- | --- |
| `slop run` | Create a job and run the complete pipeline |
| `slop resume` | Continue a job or rerun stages |
| `slop status` | Show every stage and its state |
| `slop list` | List jobs in the workdir root |
| `slop plan` | Pretty-print the final assembly plan |

### Start a run

```bash
uv run slop run VIDEO --name NAME [OPTIONS]
```

Common options:

| Option | Meaning |
| --- | --- |
| `--description` | Context supplied to scene selection |
| `--type movie\|episode` | Content type |
| `--subtitles FILE` | Explicit SRT, ASS, or VTT transcript source |
| `--config FILE` | Use a TOML file instead of the discovered `config.toml` |
| `--profile NAME` | Override the configured output profile for this invocation |
| `--workdir DIR` | Override the job root |
| `--device cpu\|gpu` | Select the inference device |
| `--verbose` | Enable verbose console logging |

Use the long forms of `--description` and `--device`; both are currently shown
with `-d` in generated help.

Transcript precedence is:

1. an explicit `--subtitles` file;
2. the best embedded text subtitle stream matching the configured language;
3. STT.

An invalid explicit subtitle file is a hard error. An unusable embedded stream
may fall back to STT.

### Inspect jobs

```bash
uv run slop list
uv run slop status <job-id>
uv run slop plan <job-id>
```

Job IDs may be abbreviated to a unique prefix. If jobs live outside the
configured root, pass the same root when inspecting them:

```bash
uv run slop status <job-id> --workdir /path/to/runs
```

### Resume or rerun

Continue the first incomplete or artifact-missing stage:

```bash
uv run slop resume <job-id>
```

Rerun one stage and everything after it:

```bash
uv run slop resume <job-id> --from-stage select_scenes
```

Rerun the entire pipeline:

```bash
uv run slop resume <job-id> --force
```

CPU jobs need `--device cpu` again when resumed:

```bash
uv run slop resume <job-id> --device cpu
```

Configuration is loaded again on resume rather than embedded in the job. Pass
the same `--config` and `--workdir` values when they are not the repository
defaults, and keep render-related settings consistent unless you intentionally
rerun from the relevant stage. If the original run used `--profile`, put that
profile in the configuration used for the resume because `resume` has no
`--profile` option.

Valid stage names are:

```text
probe
extract_audio
detect_silence
transcribe
select_scenes
plan_commentary
synthesize
assemble_plan
render_audio
transcribe_final
subtitles
render
```

## Configuration

Slop Machine looks for `config.toml` in the current directory unless
`--config` supplies another file. Every setting is optional.

The complete, commented configuration reference is
[`config.example.toml`](config.example.toml). Defaults are owned by
[`app/config.py`](app/config.py); keep those two files synchronized when adding
or changing settings.

Configuration sections:

| Section | Controls |
| --- | --- |
| top level | Language and inference device |
| `[paths]` | Job root and ffmpeg executables |
| `[providers.*]` | Provider selection and provider-specific options |
| `[selection]` | Scene count, minimum span, soft target, and hard duration cap |
| `[commentary]` | Narration count, length, and padding |
| `[silence]` | ffmpeg silence-detection thresholds |
| `[placement]` | Source-audio level beneath narration |
| `[output]` | Profile, framing, frame rate, encoding, and loudness |
| `[subtitles]` | Caption generation, typography, timing, and placement |
| `[tts]` | Common TTS voice value |

A `.env` file in the current directory can supply `SLOP_*` values. Existing
process environment variables win over `.env` entries.

General environment overrides:

```text
SLOP_WORKDIR_ROOT
SLOP_FFMPEG_BIN
SLOP_FFPROBE_BIN
SLOP_DEVICE
SLOP_PROFILE
```

Provider connection variables:

```text
SLOP_LLM_BASE_URL
SLOP_LLM_API_KEY
SLOP_LLM_MODEL
SLOP_FISH_API_KEY
SLOP_FISH_MODEL
SLOP_FISH_REFERENCE_ID
```

CLI overrides apply last for the options exposed by a command. Provider options
take precedence over their corresponding provider environment variables.
Because `run` and `resume` expose a device option that currently defaults to
GPU, CPU users should pass `--device cpu` instead of relying on
`SLOP_DEVICE`.

Never commit `config.toml`, `.env`, downloaded models, generated media, or
anything under `runs/`.

## Output and captions

Three output profiles are available:

| Profile | Result |
| --- | --- |
| `vertical_9_16_blurpad` | 1080×1920 foreground over a blurred vertical background |
| `vertical_9_16` | 1080×1920 center crop that fills the frame |
| `preserve` | Source framing and dimensions, rounded to encoder-safe even values |

The blurpad profile center-crops the foreground before fitting it into the
vertical frame. There is no subject tracking. Increase `crop_width_ratio`
toward the full source width to preserve more of the sides, use
`vertical_9_16` for a full-frame hard crop, or use `preserve` to retain the
source framing.

If `output.fps` is unset, the source frame rate is used subject to
`output.max_fps`. The blurred background is intentionally rendered at a lower
internal scale while the foreground remains full resolution.

Captions are generated from a fresh transcription of `final_audio.m4a`, not
from the source transcript. Known narration text replaces STT output inside
narration windows, caption groups do not cross narration boundaries, and
vertical placement is measured against the visible picture rather than padded
frame space.

Set `[subtitles].enabled = false` to render without visible captions. The final
audio transcription stage still runs as part of the fixed pipeline.

## Jobs, artifacts, and recovery

Each job gets a timestamped, unique ID derived from the show name:

```text
runs/
└── <job-id>/
    ├── job.json
    ├── job.log
    ├── media.json
    ├── audio.wav
    ├── silences.json
    ├── sentences.json
    ├── selection.json
    ├── scenes.json
    ├── commentary.json
    ├── tts.json
    ├── tts/
    ├── plan.json
    ├── final_audio.m4a
    ├── final_segments.json
    ├── captions.ass
    ├── captions.json
    ├── output.mp4
    └── report.json
```

`job.json` records stage status and errors. A stage is considered reusable only
when its status is complete and all of its declared artifacts still exist.
When rerunning from a stage, earlier artifacts are required and that stage plus
all downstream stages execute again.

Useful files:

- `output.mp4` — final video
- `report.json` — final duration, cap result, scene count, caption statistics,
  dropped-scene count, and warnings
- `plan.json` — resolved clips, narration overlays, timing, and budget decisions
- `job.log` — stage-by-stage diagnostic log
- `sentences.json` — normalized source transcript used for selection
- `final_segments.json` — fresh transcription of the rendered audio

## How the pipeline works

```text
probe → extract_audio → detect_silence → transcribe → select_scenes
→ plan_commentary → synthesize → assemble_plan → render_audio
→ transcribe_final → subtitles → render
```

| Stage | Responsibility | Primary artifact |
| --- | --- | --- |
| `probe` | Validate streams and read media metadata | `media.json` |
| `extract_audio` | Produce mono audio for source STT | `audio.wav` |
| `detect_silence` | Find source silence intervals | `silences.json` |
| `transcribe` | Build normalized, indexed source sentences | `sentences.json` |
| `select_scenes` | Ask the LLM for sentence ranges, then resolve timestamps locally | `selection.json`, `scenes.json` |
| `plan_commentary` | Ask the LLM for optional narrative bridges | `commentary.json` |
| `synthesize` | Generate narration audio and measure its real duration | `tts.json`, `tts/*.wav` |
| `assemble_plan` | Apply budgeting, resolve anchors, and place narration | `plan.json` |
| `render_audio` | Render, mix, duck, normalize, and encode the full audio timeline | `final_audio.m4a` |
| `transcribe_final` | Transcribe the exact audio that will ship | `final_segments.json` |
| `subtitles` | Restore known narration text and write ASS captions | `captions.ass`, `captions.json` |
| `render` | Perform the single video encode and copy in the AAC audio | `output.mp4`, `report.json` |

Scene selection receives numbered transcript sentences with readable
timecodes, plus the soft duration target, but never the hard cap. The LLM
returns sentence ranges rather than clip timestamps; the application validates
those ranges and resolves their exact source timestamps from the transcript.

Budgeting enforces the hard cap downstream. It drops the least important scenes
when necessary but always retains at least one. Narration stays attached to its
target scene: placement borrows preceding source footage when it fits, otherwise
it can freeze the scene boundary and extend that clip. The finished render is
probed again to verify its duration.

Rendering audio first is what allows captions to match the final mix without an
intermediate video. The render stage then cuts, normalizes, freeze-pads,
concatenates, and captions all scenes in one ffmpeg video filter graph.

## Troubleshooting

### `GPU requested but CUDA is not available`

Use the CPU extra and pass the CPU device explicitly:

```bash
uv sync --extra cpu
uv run slop run VIDEO --name NAME --device cpu
```

Use `--device cpu` on later `resume` commands as well. Remove any
`options.device = "cuda"` value from `[providers.stt]` or
`[providers.tts]`: an explicit provider device takes precedence over the
global CLI device. Set it to `"cpu"` only if you intentionally want to pin
that provider instead.

### `Inference packages not installed`

Install one real-provider bundle:

```bash
uv sync --extra gpu
# or
uv sync --extra cpu
```

### A local model directory is missing

Download the required model:

```bash
uv run scripts/download_models.py stt
uv run scripts/download_models.py tts
```

Then confirm the configured paths match the directories under `models/`.

### The LLM endpoint rejects the response format

Some OpenAI-compatible endpoints implement JSON mode but not strict JSON
Schema. Set:

```toml
[providers.llm]
name = "openai"
options.structured_output_mode = "json_object"
```

Client-side schema and business-rule validation still applies.

### A job failed partway through

Inspect the recorded error and log, correct the provider or configuration
problem, then resume:

```bash
uv run slop status <job-id>
uv run slop resume <job-id>
```

If an upstream input or setting changed, rerun from the earliest affected
stage with `--from-stage`.

### ffmpeg cannot render captions

Confirm that the installed build exposes the ASS filter:

```bash
ffmpeg -filters
```

Install an ffmpeg build with `libass` support if the filter is absent.

## Development

The core install deliberately excludes inference libraries. Providers depend
on protocols and import optional SDKs lazily, so development checks run without
models, network access, or a GPU.

Repository layout:

```text
app/
  models/       Pydantic models for persisted artifacts
  media/        ffmpeg wrapper, parsing, profiles, captions, and assembly
  services/     Selection, commentary, budgeting, placement, and captions
  providers/    Protocols, registry, mocks, and optional real providers
  pipeline/     Stage orchestration, job context, and resume behavior
  prompts/      LLM prompt templates
tests/
  unit/         One first-party component with collaborators faked
  integration/  Components collaborating or a real process/package boundary
  e2e/          Complete CLI and pipeline workflows
```

Install the core and development dependencies:

```bash
uv sync
```

Run the required checks:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
```

Run a narrower test boundary while iterating:

```bash
uv run pytest -q tests/unit
uv run pytest -q tests/integration
uv run pytest -q tests/e2e
```

Install the repository hooks:

```bash
uv run pre-commit install --hook-type pre-commit --hook-type pre-push
```

Before changing tests, read
[`.opencode/skills/testing-doctrine/SKILL.md`](.opencode/skills/testing-doctrine/SKILL.md).
The repository-wide engineering contract is in [`AGENTS.md`](AGENTS.md).
