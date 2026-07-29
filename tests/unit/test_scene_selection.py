"""Step 2 (select_scenes): the LLM picks 3-5 scenes, each a run of >=2
consecutive sentence indices, after writing a <=500-word summary.

Spec under test:
- The LLM is shown per-sentence start-end timecodes and a target runtime (from
  config, in minutes); the hard cap is never disclosed.
- A scene is an inclusive [start, end] range of sentence indices.
- Constraints: 3-5 scenes, each spanning at least 2 sentences, indices within
  the transcript, start <= end, and no overlapping ranges (adjacent is fine).
- Summary over 500 words and importance outside 1-10 are rejected.
- On any invalid response the LLM gets exactly one corrective retry.
- Validated scenes are sorted chronologically and resolved to the original
  source-video timestamps (start of the first sentence, end of the last).
"""

import json

import pytest

from app.config import SelectionSettings
from app.errors import ValidationError
from app.models.transcript import Sentence
from app.providers.mock import MockLLM
from app.services.scene_selection import parse_response, resolve_scenes, select_scenes

CFG = SelectionSettings(
    min_scenes=3,
    max_scenes=5,
    min_scene_sentences=2,
    llm_target_duration_s=150.0,
    max_duration_s=999.0,
)

# 16 sentences, 5s each back-to-back starting at 1000s (16:40.0). Distinctive
# timestamps make timecodes greppable and prove they flow from the sentence
# times, not a hard-coded string.
SENTENCES = [
    Sentence(index=i, start=1000.0 + i * 5.0, end=1000.0 + (i + 1) * 5.0, text=f"line {i}")
    for i in range(16)
]
N = len(SENTENCES)


def payload(scenes: list[dict], summary: str = "A fine episode.") -> str:
    return json.dumps({"summary": summary, "scenes": scenes})


def scene(start: int, end: int, importance: int = 5) -> dict:
    return {"start": start, "end": end, "reason": f"why {start}-{end}", "importance": importance}


VALID = payload(
    [
        scene(10, 11, importance=6),
        scene(0, 1, importance=9),  # intentionally unordered
        scene(4, 6, importance=8),
    ]
)


# --------------------------------------------------------------- happy path


def test_valid_response_parses_and_is_sorted_chronologically():
    result = parse_response(VALID, n_sentences=N, cfg=CFG)
    assert [(s.start, s.end) for s in result.scenes] == [(0, 1), (4, 6), (10, 11)]
    assert result.summary == "A fine episode."
    assert result.scenes[0].reason == "why 0-1"


def test_adjacent_scenes_do_not_count_as_overlap():
    raw = payload([scene(0, 1), scene(2, 4), scene(5, 6)])
    result = parse_response(raw, n_sentences=N, cfg=CFG)
    assert len(result.scenes) == 3


def test_resolution_attaches_original_timestamps():
    result = parse_response(VALID, n_sentences=N, cfg=CFG)
    scenes = resolve_scenes(result, SENTENCES)
    assert [s.position for s in scenes] == [1, 2, 3]
    first = scenes[0]
    assert (first.start_index, first.end_index) == (0, 1)
    assert first.start_s == SENTENCES[0].start
    assert first.end_s == SENTENCES[1].end
    middle = scenes[1]
    assert middle.start_s == SENTENCES[4].start
    assert middle.end_s == SENTENCES[6].end


def test_markdown_fences_are_tolerated():
    result = parse_response(f"```json\n{VALID}\n```", n_sentences=N, cfg=CFG)
    assert len(result.scenes) == 3


# -------------------------------------------------------------- constraints


def test_too_few_scenes_rejected():
    raw = payload([scene(0, 1), scene(3, 4)])
    with pytest.raises(ValidationError, match="between 3 and 5"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_too_many_scenes_rejected():
    raw = payload([scene(0, 1), scene(2, 3), scene(4, 5), scene(6, 7), scene(8, 9), scene(10, 11)])
    with pytest.raises(ValidationError, match="between 3 and 5"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_single_sentence_scene_rejected():
    raw = payload([scene(0, 1), scene(3, 4), scene(6, 6)])
    with pytest.raises(ValidationError, match="at least 2 consecutive sentences"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_overlapping_scenes_rejected():
    raw = payload([scene(0, 2), scene(2, 4), scene(6, 7)])
    with pytest.raises(ValidationError, match="overlap"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_index_beyond_transcript_rejected():
    raw = payload([scene(0, 1), scene(3, 4), scene(6, N)])
    with pytest.raises(ValidationError, match="out of range"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_start_after_end_rejected():
    raw = payload([scene(0, 1), scene(5, 4), scene(7, 8)])
    with pytest.raises(ValidationError, match="start > end"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_summary_over_500_words_rejected():
    raw = payload([scene(0, 1), scene(3, 4), scene(6, 7)], summary=" ".join(["word"] * 501))
    with pytest.raises(ValidationError, match="schema validation"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_importance_outside_1_to_10_rejected():
    raw = payload([scene(0, 1), scene(3, 4), scene(6, 7, importance=11)])
    with pytest.raises(ValidationError, match="schema validation"):
        parse_response(raw, n_sentences=N, cfg=CFG)


def test_non_json_rejected():
    with pytest.raises(ValidationError, match="no JSON object"):
        parse_response("sure, here you go!", n_sentences=N, cfg=CFG)


# --------------------------------------------------------- service behavior


def _select(llm: MockLLM):
    return select_scenes(
        llm,
        show_name="The Show",
        description=None,
        content_type="movie",
        sentences=SENTENCES,
        cfg=CFG,
    )


def test_retry_once_on_invalid_then_success():
    llm = MockLLM(["garbage", VALID])
    result, scenes = _select(llm)
    assert len(result.scenes) == 3
    assert len(scenes) == 3
    assert len(llm.calls) == 2
    assert "previous response was invalid" in llm.calls[1]["user"]


def test_task_instructions_and_transcript_are_sent_in_distinct_roles():
    llm = MockLLM([VALID])
    _select(llm)
    call = llm.calls[0]
    assert "highlights editor" in call["system"]
    assert "cold viewer" in call["system"]
    assert "story spine" in call["system"]
    assert "The Show" not in call["system"]
    assert "The Show" in call["user"]
    assert "[0] 16:40.0-16:45.0 line 0" in call["user"]
    assert "2.5 minutes" in call["user"]
    assert "sum the duration of each selected range" in call["user"]
    assert "not the elapsed time" in call["user"]
    assert "999" not in call["system"]
    assert "999" not in call["user"]
    assert "===SYSTEM===" not in call["system"]
    assert "===USER===" not in call["user"]


def test_retry_exhausted_raises():
    llm = MockLLM(["garbage", "still garbage"])
    with pytest.raises(ValidationError):
        _select(llm)
    assert len(llm.calls) == 2


def test_empty_transcript_rejected():
    llm = MockLLM([VALID])
    with pytest.raises(ValidationError, match="empty transcript"):
        select_scenes(
            llm,
            show_name="Show",
            description=None,
            content_type="episode",
            sentences=[],
            cfg=CFG,
        )
    assert llm.calls == []
