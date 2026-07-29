---
name: testing-doctrine
description: Rules for reviewing, writing, changing, moving, or deleting tests in this repository. Use for any work under tests/, any test or TDD request, bug fix, or behavior change.
---

# Testing Doctrine

## The purpose of this suite

**Tests specify behavior. They do not describe the current implementation.**

A test earns its place by protecting a product rule, a contract between
components, or behavior observable at a supported boundary. It should still
pass if the implementation is replaced with a different design that honors
the same contract.

Do not begin with the code and ask, "What can I assert?" Begin with the rule
and ask, "What evidence would prove this rule to a user or neighboring
component?"

## Before writing a test

Write the rule in one plain sentence. Then answer:

1. **Source:** Where does this rule come from?
   - the user's requested behavior;
   - a documented repository invariant;
   - a public component or artifact contract;
   - a confirmed regression whose correct behavior is known.
2. **Observable:** What output, artifact, error, or boundary interaction proves
   the rule?
3. **Owner:** Which existing test is responsible for this rule? If one already
   owns it, strengthen or replace that test instead of adding another.
4. **Level:** What is the lowest test level that can observe the behavior
   faithfully?

If the source or observable cannot be stated clearly, do not write the test.
Clarify the behavior first. Never infer a specification from private code.

## Test levels and locations

Every collected test lives in exactly one of these directories:

```text
tests/
  unit/          one first-party component; collaborators are faked
  integration/   component collaboration or a real process/package boundary
  e2e/           a complete workflow from user input to final output
  conftest.py    fixtures genuinely shared across levels
  support.py     shared test data, not fixtures
```

Pytest assigns the matching `unit`, `integration`, or `e2e` marker from the
directory and rejects tests outside these levels.

### Unit

Use a unit test when one component can prove the rule through its supported
interface. Fake its collaborators. A temporary file is acceptable when
reading or writing that file is the component's own contract.

Examples: scene validation, budgeting policy, caption grouping, provider
request mapping with a fake SDK, actionable provider errors.

### Integration

Use an integration test when the rule depends on real collaboration between
components or a real boundary that a fake would hide.

Examples: ffmpeg against synthetic media, pipeline stage-to-artifact handoff,
subtitle-source precedence across probing and transcription, package import
hygiene, lightweight CLI commands backed by the job store.

### End to end

Use an end-to-end test only for a complete supported workflow. Enter through a
user-facing boundary or full pipeline boundary and assert the shipped outcome.
Mock inference providers keep it deterministic and offline; real ffmpeg is
allowed.

End-to-end tests protect a few critical journeys and cross-stage invariants.
They are not a second copy of every unit and integration assertion. Exact
overlay math belongs to placement tests; an end-to-end test should prove that
the final video, audio, captions, report, and resume behavior work together.

### Choosing a level

Choose the lowest level that can fail for the right reason:

- If one pure component proves it, use `unit`.
- If fidelity requires a real boundary or multiple components, use
  `integration`.
- If the rule is specifically about the complete shipped journey, use `e2e`.

Stopping after the relevant boundary is a feature. Running later pipeline
stages adds cost and unrelated failure modes, not confidence.

## What to assert

Assert supported, behavior-bearing evidence:

- returned domain models and values;
- persisted artifact contents and required files;
- actionable typed errors;
- provider requests at the provider protocol boundary;
- rendered media properties or audible/visible content;
- user-visible CLI output and exit status.

Multiple assertions are appropriate when they describe one coherent outcome.
Split the test when failures would represent independent rules.

Use distinctive inputs that make a violation obvious. Pin every setting that
matters to the rule with deliberate non-default values. Match errors on the
actionable fragment, not the entire message.

For prompt contracts, assert required or forbidden content and message roles.
Never snapshot the full prompt. The scene-selection prompt, for example, must
show sentence timecodes and the soft target while withholding the hard cap.

## What not to test

Do not test:

- private helpers, internal data flow, local variable shapes, or a chosen
  algorithm;
- calls between internal functions unless that interaction is itself the
  documented boundary contract;
- pydantic, ffmpeg, an SDK, or Python behavior that this project does not own;
- configuration defaults merely because fields have defaults;
- exact default values—defaults live only in `app/config.py`, and tests pass
  behavior-relevant settings explicitly;
- getters, constructors, or serialization round trips with no independent
  behavioral rule;
- every enum member or option solely to increase coverage;
- the same rule with cosmetically different fixture data;
- network, GPU, API keys, real inference services, or optional inference
  packages.

A characterization test that freezes accidental current behavior is not a
safety net. Replace it with a known contract or delete it.

## Redundancy and suite ownership

Every rule should have one clear owner at the cheapest faithful level.

- Do not repeat a unit assertion in integration and end-to-end tests.
- A broader test may assert a cross-boundary invariant that depends on the
  same feature, but it must protect a different failure.
- Parameterize one rule across inputs only when each input represents a
  meaningful behavior dimension, such as mono versus 5.1 audio.
- Do not create separate tests for several examples in the same equivalence
  class.
- Do not keep a weak smoke test when a stronger test protects the identical
  rule with equal or lower cost.

When auditing overlap, ask: "If test A were deleted, what unique regression
could test B not catch?" If there is no concrete answer, keep the clearer,
cheaper test.

## Fakes, fixtures, and test data

- Fake third-party SDKs and inference providers at their boundary. Test what
  this project sends, accepts, returns, and reports—not the dependency's own
  behavior.
- Inject fake SDK modules through `sys.modules`; never import or call the real
  inference service in tests.
- Use mock providers for full-pipeline tests.
- Use real ffmpeg only when media-boundary fidelity matters, with the synthetic
  fixtures and `requires_ffmpeg`.
- Keep a fixture at the narrowest scope that serves more than one test module.
  Keep small model builders near their owning module.
- Import reusable data from `tests.support`; never import `tests.conftest`
  directly.
- Give fixtures awkward real-world properties when those properties define the
  risk: channel layouts, timestamp precision, malformed subtitles, or missing
  word timings.

Fixtures are test inputs, not hidden arrangements. A reader should understand
why each important value was chosen.

## Errors, retries, and negative paths

Negative tests are required for rejection rules that protect user data,
pipeline validity, or an actionable recovery path.

- Test each independent rejection rule at its owner level.
- Match the remedy or violated rule in typed error messages.
- When retry count is a documented contract, test recovery and exhaustion.
  Counting calls at an external provider boundary is valid evidence for that
  contract.
- Do not manufacture every theoretically invalid input. Cover distinct
  validation rules and meaningful equivalence classes.

## Workflow

### New behavior

1. Translate the request into a short behavior list.
2. Search for the existing owner of each rule.
3. Choose the lowest faithful level.
4. Write or revise the test from the rule, not from implementation structure.
5. Confirm the test fails for the missing behavior, then implement.

### Bug fix

Reproduce the user-visible failure at the lowest faithful boundary. Confirm the
new test fails for the right reason, fix the behavior, and keep the test as the
regression contract.

### Specification change

Rewrite or remove tests for the old rule before implementing the new rule. Do
not patch expected values merely to match changed code.

### Refactor

Tests should not change when behavior is unchanged. If they must change because
private structure moved, rewrite them once against the supported boundary.

### Review or reorganization

For every test module:

1. identify the behavior it owns;
2. place it by the boundary it actually exercises;
3. split modules that mix levels;
4. remove default-only, framework-only, and duplicate tests;
5. keep shared fixtures and helpers no broader than necessary.

Moving a test does not improve it by itself. Classification and assertions
must agree.

## Project-specific non-negotiables

- The core suite installs no inference extras.
- Missing extras raise `ProviderError` with `uv sync --extra gpu`.
- Provider SDKs are faked; tests never use the network.
- Real media tests skip cleanly when ffmpeg is absent.
- Final captions come from freshly transcribed final audio, with synthesized
  narration text substituted inside narration windows.
- Import hygiene ensures importing `app.*` never loads inference packages.
- Agents run pytest without asking. During code or test changes, run the
  narrowest relevant level while iterating and the full suite before
  finishing. Also run:

```bash
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run basedpyright
```

Targeted level commands are:

```bash
uv run pytest -q tests/unit
uv run pytest -q tests/integration
uv run pytest -q tests/e2e
```

## Final review checklist

- [ ] Every test states a product rule, component contract, or confirmed
      regression.
- [ ] Every rule has one clear owner with no redundant coverage.
- [ ] The test uses the lowest faithful level and correct directory.
- [ ] Assertions observe supported behavior, not private structure.
- [ ] Behavior-relevant settings are explicit and not copied defaults.
- [ ] Test data makes the failure visible and represents a meaningful class.
- [ ] Errors are matched on actionable content.
- [ ] No test needs network, GPU, secrets, or optional inference packages.
- [ ] The suite still reads as a concise specification of the product.

## Durable lessons

- Keep model builders near the tests that own them so artifact evolution does
  not break unrelated modules.
- Document why example fixtures omit or include important data; for example,
  missing word timings deliberately exercise caption fallback.
- Assert media content where content is the rule. Duration alone cannot prove
  narration played in its planned window.
- Add realistic fixture dimensions when a bug exposes a missing class, such as
  5.1 audio; do not add several cosmetic examples.
- Preserve broad end-to-end invariants such as duration caps, but leave exact
  arithmetic ownership to focused unit tests.
