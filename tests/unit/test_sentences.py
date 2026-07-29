"""Step 1 (transcribe): the transcript becomes the normalized sentence list.

Spec: one sentence per non-empty input unit (STT segment or subtitle cue),
chronological order, contiguous indices from 0, text stripped, timestamps
preserved untouched. Subtitle cue text additionally arrives "ready and
clean": markup stripped, lines joined, dialogue dashes and leading sound
descriptions removed.

Also: which embedded subtitle stream (if any) becomes the transcript source.
"""

from app.models.media import SubtitleStream
from app.models.transcript import STTSegment, SubtitleCue
from app.services.sentences import (
    pick_subtitle_stream,
    sentences_from_cues,
    sentences_from_segments,
)


def seg(index: int, start: float, end: float, text: str) -> STTSegment:
    return STTSegment(index=index, start=start, end=end, text=text)


def test_each_segment_becomes_one_sentence_with_its_timestamps():
    sentences = sentences_from_segments(
        [seg(0, 1.0, 3.5, "Hello there."), seg(1, 4.0, 6.0, "Bye now.")]
    )
    assert len(sentences) == 2
    assert (sentences[0].start, sentences[0].end) == (1.0, 3.5)
    assert (sentences[1].start, sentences[1].end) == (4.0, 6.0)
    assert sentences[0].text == "Hello there."


def test_indices_are_contiguous_from_zero_regardless_of_segment_indices():
    sentences = sentences_from_segments(
        [seg(7, 1.0, 2.0, "a"), seg(42, 3.0, 4.0, "b"), seg(99, 5.0, 6.0, "c")]
    )
    assert [s.index for s in sentences] == [0, 1, 2]


def test_text_is_stripped():
    sentences = sentences_from_segments([seg(0, 0.0, 1.0, "  padded text  ")])
    assert sentences[0].text == "padded text"


def test_empty_and_whitespace_segments_are_dropped():
    sentences = sentences_from_segments(
        [seg(0, 0.0, 1.0, ""), seg(1, 2.0, 3.0, "   "), seg(2, 4.0, 5.0, "real")]
    )
    assert [s.text for s in sentences] == ["real"]
    assert sentences[0].index == 0


def test_output_is_chronological_even_if_segments_arrive_unordered():
    sentences = sentences_from_segments([seg(0, 10.0, 12.0, "later"), seg(1, 0.0, 2.0, "earlier")])
    assert [s.text for s in sentences] == ["earlier", "later"]
    assert [s.index for s in sentences] == [0, 1]


def test_no_segments_means_no_sentences():
    assert sentences_from_segments([]) == []


# --- Subtitle cues: one cue = one sentence, cleaned -----------------------


def cue(start: float, end: float, text: str) -> SubtitleCue:
    return SubtitleCue(start=start, end=end, text=text)


def test_each_cue_becomes_one_sentence_with_its_timestamps():
    sentences = sentences_from_cues([cue(1.0, 3.5, "Hello there."), cue(4.0, 6.0, "Bye now.")])
    assert len(sentences) == 2
    assert (sentences[0].start, sentences[0].end) == (1.0, 3.5)
    assert (sentences[1].start, sentences[1].end) == (4.0, 6.0)
    assert [s.index for s in sentences] == [0, 1]


def test_cues_are_ordered_chronologically_with_contiguous_indices():
    sentences = sentences_from_cues([cue(10.0, 12.0, "later"), cue(0.0, 2.0, "earlier")])
    assert [s.text for s in sentences] == ["earlier", "later"]
    assert [s.index for s in sentences] == [0, 1]


def test_cue_markup_is_stripped():
    text = '{\\an8}<i>Hello</i> <font color="#fff">there</font>.'
    sentences = sentences_from_cues([cue(0.0, 1.0, text)])
    assert sentences[0].text == "Hello there."


def test_multiline_cue_is_joined_and_dialogue_dashes_stripped():
    sentences = sentences_from_cues([cue(0.0, 2.0, "- Hello there.\n- General Kenobi.")])
    assert sentences[0].text == "Hello there. General Kenobi."


def test_leading_sound_descriptions_are_removed():
    sentences = sentences_from_cues(
        [cue(0.0, 1.0, "[MUSIC PLAYING] Hello."), cue(2.0, 3.0, "(GASPS) What?")]
    )
    assert [s.text for s in sentences] == ["Hello.", "What?"]


def test_cues_left_empty_by_cleaning_are_dropped():
    sentences = sentences_from_cues([cue(0.0, 1.0, "[MUSIC PLAYING]"), cue(2.0, 3.0, "real")])
    assert [s.text for s in sentences] == ["real"]
    assert sentences[0].index == 0


def test_no_cues_means_no_sentences():
    assert sentences_from_cues([]) == []


# --- Picking the embedded subtitle stream ---------------------------------


def stream(
    index: int, *, codec: str = "subrip", language: str | None = "eng", title: str | None = None
) -> SubtitleStream:
    return SubtitleStream(index=index, codec=codec, language=language, title=title)


def test_picks_the_text_stream_matching_the_configured_language():
    chosen = pick_subtitle_stream([stream(2, language="bul"), stream(5, language="eng")], "en")
    assert chosen is not None
    assert chosen.index == 5


def test_other_languages_are_not_picked():
    assert pick_subtitle_stream([stream(2, language="bul")], "en") is None


def test_untagged_streams_are_not_picked():
    assert pick_subtitle_stream([stream(2, language=None)], "en") is None


def test_image_based_subtitles_are_never_picked():
    picked = pick_subtitle_stream([stream(2, codec="hdmv_pgs_subtitle")], "en")
    assert picked is None


def test_non_sdh_track_is_preferred_even_at_a_higher_index():
    chosen = pick_subtitle_stream(
        [stream(2, title="English (SDH)"), stream(7, title="English")], "en"
    )
    assert chosen is not None
    assert chosen.index == 7
