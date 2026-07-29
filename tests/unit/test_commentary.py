import json

import pytest

from app.config import CommentarySettings
from app.errors import ValidationError
from app.models.selection import Scene
from app.models.transcript import Sentence
from app.providers.mock import MockLLM
from app.services.commentary import parse_response, plan_commentary

CFG = CommentarySettings(max_count=3, max_words=10, pad_s=0.3)

SENTENCES = [
    Sentence(index=0, start=0.0, end=2.5, text="first one"),
    Sentence(index=1, start=2.5, end=5.0, text="second one"),
    Sentence(index=2, start=6.0, end=8.0, text="third one"),
    Sentence(index=3, start=8.0, end=10.0, text="fourth one"),
]

SCENES = [
    Scene(
        position=1,
        start_index=0,
        end_index=1,
        start_s=0.0,
        end_s=5.0,
        reason="r0",
        importance=8,
    ),
    Scene(
        position=2,
        start_index=2,
        end_index=3,
        start_s=6.0,
        end_s=10.0,
        reason="r1",
        importance=9,
    ),
]

VALID = json.dumps(
    {
        "commentaries": [
            {"after_scene": 1, "text": "And it was never the same."},
            {"after_scene": 0, "text": "It all starts here."},
        ]
    }
)


def test_valid_parses_and_sorts_by_anchor():
    plan = parse_response(VALID, n_scenes=2, cfg=CFG)
    assert [c.after_scene for c in plan.commentaries] == [0, 1]


def test_empty_commentaries_allowed():
    plan = parse_response('{"commentaries": []}', n_scenes=2, cfg=CFG)
    assert plan.commentaries == []


def test_anchor_out_of_range_raises():
    raw = json.dumps({"commentaries": [{"after_scene": 2, "text": "too far"}]})
    with pytest.raises(ValidationError, match="out of range"):
        parse_response(raw, n_scenes=2, cfg=CFG)


def test_duplicate_anchor_raises():
    raw = json.dumps(
        {
            "commentaries": [
                {"after_scene": 1, "text": "one"},
                {"after_scene": 1, "text": "two"},
            ]
        }
    )
    with pytest.raises(ValidationError, match="duplicate"):
        parse_response(raw, n_scenes=2, cfg=CFG)


def test_too_many_commentaries_raises():
    raw = json.dumps(
        {
            "commentaries": [
                {"after_scene": 0, "text": "a"},
                {"after_scene": 1, "text": "b"},
                {"after_scene": 2, "text": "c"},
                {"after_scene": 3, "text": "d"},
            ]
        }
    )
    with pytest.raises(ValidationError, match="max is 3"):
        parse_response(raw, n_scenes=3, cfg=CFG)


def test_word_cap_raises():
    raw = json.dumps({"commentaries": [{"after_scene": 0, "text": " ".join(["w"] * 11)}]})
    with pytest.raises(ValidationError, match="max is 10"):
        parse_response(raw, n_scenes=2, cfg=CFG)


def test_empty_text_raises():
    raw = json.dumps({"commentaries": [{"after_scene": 0, "text": "   "}]})
    with pytest.raises(ValidationError, match="empty"):
        parse_response(raw, n_scenes=2, cfg=CFG)


def _plan(llm: MockLLM):
    return plan_commentary(
        llm,
        show_name="The Show",
        content_type="episode",
        summary="A summary.",
        scenes=SCENES,
        sentences=SENTENCES,
        cfg=CFG,
    )


def test_retry_once_on_invalid_then_success():
    llm = MockLLM(["nope", VALID])
    plan = _plan(llm)
    assert len(plan.commentaries) == 2
    assert len(llm.calls) == 2


def test_commentary_brief_is_sparse_spoiler_safe_and_sent_in_distinct_roles():
    llm = MockLLM([VALID])
    _plan(llm)
    call = llm.calls[0]
    assert "connective tissue" in call["system"]
    assert "The Show" not in call["system"]
    assert "The Show" in call["user"]
    assert "ceiling, not a quota" in call["user"]
    assert "Do not reveal the target scene's key turn" in call["user"]
    assert "10 words" in call["user"]
    assert "===SYSTEM===" not in call["system"]
    assert "===USER===" not in call["user"]
