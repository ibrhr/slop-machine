from pathlib import Path

import pytest

from app.config import SubtitlesSettings
from app.errors import SubtitlesError
from app.models.timeline import AssemblyPlan, CommentaryOverlay, SceneClip
from app.models.transcript import STTSegment, WordTiming
from app.services.captions import (
    build_caption_events,
    replace_known_narration,
    words_from_segments,
)

CFG = SubtitlesSettings(max_words_per_caption=3, max_caption_s=2.0, word_gap_s=0.5, tail_pad_s=0.15)


def w(start: float, end: float, text: str) -> WordTiming:
    return WordTiming(start=start, end=end, text=text)


def seg(start: float, end: float, text: str, words: list[WordTiming] | None) -> STTSegment:
    return STTSegment(index=0, start=start, end=end, text=text, words=words)


# --------------------------------------------------------- words_from_segments


def test_words_passthrough_sorted():
    segments = [seg(0.0, 2.0, "b a", [w(1.0, 1.5, "b"), w(0.0, 0.5, "a")])]
    words, fallback = words_from_segments(segments, require_word_timings=False)
    assert fallback is None
    assert [x.text for x in words] == ["a", "b"]


def test_even_distribution_fallback():
    segments = [seg(0.0, 3.0, "one two three", None)]
    words, fallback = words_from_segments(segments, require_word_timings=False)
    assert fallback == "even_distribution"
    assert [x.text for x in words] == ["one", "two", "three"]
    assert words[0].start == 0.0
    assert words[1].start == 1.0
    assert words[2].end == 3.0


def test_mixed_segments_distribute_only_missing():
    segments = [
        seg(0.0, 1.0, "kept", [w(0.0, 1.0, "kept")]),
        seg(2.0, 4.0, "spread out", None),
    ]
    words, fallback = words_from_segments(segments, require_word_timings=False)
    assert fallback == "even_distribution"
    assert [x.text for x in words] == ["kept", "spread", "out"]


def test_require_word_timings_raises():
    segments = [seg(0.0, 1.0, "no words", None)]
    with pytest.raises(SubtitlesError):
        words_from_segments(segments, require_word_timings=True)


# --------------------------------------------------------- build_caption_events


def test_max_words_rule():
    words = [w(i * 0.3, i * 0.3 + 0.25, f"w{i}") for i in range(7)]
    events = build_caption_events(words, CFG)
    assert [len(e.words) for e in events] == [3, 3, 1]


def test_punctuation_rule():
    words = [w(0.0, 0.3, "Stop."), w(0.4, 0.7, "Go"), w(0.8, 1.1, "now")]
    events = build_caption_events(words, CFG)
    assert [len(e.words) for e in events] == [1, 2]


def test_gap_rule():
    words = [w(0.0, 0.3, "a"), w(2.0, 2.3, "b")]
    events = build_caption_events(words, CFG)
    assert len(events) == 2


def test_max_duration_rule():
    # 0.4s per word, no gaps; max_caption_s=2.0 caps at ~5 words but max_words=3 hits first.
    cfg = SubtitlesSettings(max_words_per_caption=10, max_caption_s=1.0, word_gap_s=99)
    words = [w(i * 0.4, i * 0.4 + 0.35, f"w{i}") for i in range(5)]
    events = build_caption_events(words, cfg)
    # Each event can hold at most 2 words before exceeding 1.0s (0.75 -> next would be 1.15)
    assert [len(e.words) for e in events] == [2, 2, 1]


def test_tail_pad_clamped_to_next_event():
    words = [w(0.0, 0.4, "Stop."), w(0.5, 0.8, "Go")]
    events = build_caption_events(words, CFG)
    assert events[0].end == 0.5  # 0.4 + 0.15 would overlap the next event; clamped
    assert events[1].end == 0.95  # 0.8 + 0.15


def test_tail_pad_applied_when_room():
    words = [w(0.0, 0.3, "Stop."), w(0.6, 0.9, "Go")]
    events = build_caption_events(words, CFG)
    assert events[0].end == 0.45  # 0.3 + 0.15, no clamp needed


def test_empty_words():
    assert build_caption_events([], CFG) == []


# ------------------------------------------------------------ narration text


def overlay(anchor: int, start: float, end: float, text: str, tts: float) -> CommentaryOverlay:
    return CommentaryOverlay(
        anchor=anchor,
        text=text,
        tts_path=Path("tts.wav"),
        tts_duration=tts,
        overlay_start=start,
        overlay_end=end,
    )


def clip(start: float, end: float, overlays: list[CommentaryOverlay]) -> SceneClip:
    return SceneClip(
        position=1,
        start_index=0,
        end_index=1,
        source_start=start,
        source_end=end,
        reason="r",
        importance=5,
        overlays=overlays,
    )


def plan(items: list[SceneClip]) -> AssemblyPlan:
    return AssemblyPlan(items=items, total_duration=0.0, llm_target_duration=0.0, max_duration=0.0)


def test_narration_spans_are_reported_in_output_time():
    """Contract for captions: a narration's span must be where it lands in the
    rendered video, not where it sat in the source."""
    first = clip(100.0, 110.0, [overlay(1, 106.0, 110.0, "bridge", tts=3.7)])
    second = clip(500.0, 520.0, [overlay(2, 515.0, 520.0, "closer", tts=4.5)])

    spans = plan([first, second]).narration_spans()

    # first scene starts at output 0; second starts after the first's 10s.
    assert spans == [(6.0, 9.7, "bridge"), (25.0, 29.5, "closer")]


def test_narration_span_accounts_for_freeze_spillover_before_a_scene():
    """A narration starting before its scene pushes the scene later in the
    output by the freeze it causes — and itself starts at output 0."""
    early = clip(100.0, 110.0, [overlay(1, 97.0, 110.0, "long one", tts=12.7)])

    assert early.lead == pytest.approx(3.0)
    assert early.part_duration == pytest.approx(13.0)
    assert plan([early]).narration_spans() == [(0.0, 12.7, "long one")]


def test_captions_use_the_narration_text_we_synthesized():
    """STT mishears our own TTS; the narration line is known exactly, so the
    captions must show it verbatim instead of the transcription."""
    words = [
        w(0.0, 0.5, "Dialogue"),
        w(2.1, 2.6, "morning"),  # STT's guess at the narration
        w(2.6, 3.1, "gets"),
        w(5.0, 5.5, "After"),
    ]
    result = replace_known_narration(words, [(2.0, 4.0, "Morty and Summer get shipped")])

    assert [x.text for x in result] == [
        "Dialogue",
        "Morty",
        "and",
        "Summer",
        "get",
        "shipped",
        "After",
    ]


def test_narration_replacement_spans_the_narration_window():
    result = replace_known_narration([], [(10.0, 12.0, "two words")])
    assert [(x.start, x.end) for x in result] == [(10.0, 11.0), (11.0, 12.0)]


def test_dialogue_outside_a_narration_window_is_untouched():
    words = [w(0.0, 1.0, "before"), w(9.0, 10.0, "after")]
    result = replace_known_narration(words, [(2.0, 4.0, "narration")])
    assert [x.text for x in result] == ["before", "narration", "after"]


def test_a_caption_never_spans_the_start_of_a_narration():
    """The scene's audio is cut dead where a narration starts, so the last
    dialogue word butts right up against it. It must not end up in the same
    caption as the narration's opening words ("I So Morty ...")."""
    words = [w(1.9, 2.0, "I"), *replace_known_narration([], [(2.0, 3.0, "So Morty")])]
    events = build_caption_events(words, CFG, breaks=[2.0, 3.0])
    assert [[x.text for x in e.words] for e in events] == [["I"], ["So", "Morty"]]


def test_a_caption_never_spans_the_end_of_a_narration():
    words = [*replace_known_narration([], [(2.0, 3.0, "the narration")]), w(3.05, 3.4, "Dialogue")]
    events = build_caption_events(words, CFG, breaks=[2.0, 3.0])
    assert [[x.text for x in e.words] for e in events] == [["the", "narration"], ["Dialogue"]]
