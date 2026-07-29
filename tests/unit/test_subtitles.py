import pytest

from app.config import SubtitlesSettings
from app.media.profiles import get_profile
from app.media.subtitles import ass_escape, format_ass_timestamp, write_ass
from app.models.transcript import WordTiming
from app.services.captions import CaptionEvent

# A 1080p landscape episode — what every profile is measured against here.
SOURCE = (1920, 1080)
# Every styling value these tests assert on is passed in explicitly: a test must
# never depend on what app/config.py happens to default to.
STYLE = SubtitlesSettings(
    font="Test Font",
    font_size_ratio=0.05,
    primary_color="&H00AAAAAA",
    highlight_color="&H00BBBBBB",
    outline=4.0,
)
# Caption baseline, as a fraction of the picture's height.
V_POSITION = 0.8


def w(start: float, end: float, text: str) -> WordTiming:
    return WordTiming(start=start, end=end, text=text)


def make_event() -> CaptionEvent:
    words = [w(1.0, 1.4, "hello"), w(1.4, 1.9, "there"), w(1.9, 2.3, "world")]
    return CaptionEvent(start=1.0, end=2.45, words=words)


def test_format_ass_timestamp():
    assert format_ass_timestamp(0.0) == "0:00:00.00"
    assert format_ass_timestamp(1.234) == "0:00:01.23"
    assert format_ass_timestamp(61.5) == "0:01:01.50"
    assert format_ass_timestamp(3661.0) == "1:01:01.00"


def test_ass_escape():
    assert ass_escape("a{b}c") == "a(b)c"
    assert ass_escape("line\nbreak") == "line break"
    assert ass_escape("back\\slash") == "back\\\\slash"


def test_write_ass_header(tmp_path):
    cfg = STYLE.model_copy(update={"alignment": 5, "shadow": 0.0})
    path = write_ass(
        [make_event()], tmp_path / "cap.ass", play_res=(1080, 1920), margin_v=717, cfg=cfg
    )
    text = path.read_text()
    assert "PlayResX: 1080" in text
    assert "PlayResY: 1920" in text
    assert "Style: Default,Test Font,54," in text  # 0.05 * the 1080 short edge
    assert ",4.0,0.0,5," in text  # outline, shadow, alignment


def test_write_ass_highlight_per_word(tmp_path):
    cfg = STYLE.model_copy(update={"highlight_active_word": True})
    path = write_ass(
        [make_event()], tmp_path / "cap.ass", play_res=(1080, 1920), margin_v=717, cfg=cfg
    )
    lines = [ln for ln in path.read_text().splitlines() if ln.startswith("Dialogue:")]
    assert len(lines) == 3  # one line per word
    # The active word is wrapped with the highlight color; others follow with primary.
    on, off = f"{{\\1c{cfg.highlight_color}&}}", f"{{\\1c{cfg.primary_color}&}}"
    assert f"{on}hello{off}" in lines[0]
    assert f"{on}there{off}" in lines[1]
    # Word windows tile the event: [1.0-1.4), [1.4-1.9), [1.9-2.45]
    assert "0:00:01.00,0:00:01.40" in lines[0]
    assert "0:00:01.40,0:00:01.90" in lines[1]
    assert "0:00:01.90,0:00:02.45" in lines[2]


def test_write_ass_plain_mode_single_line(tmp_path):
    cfg = STYLE.model_copy(update={"highlight_active_word": False})
    path = write_ass(
        [make_event()], tmp_path / "cap.ass", play_res=(1080, 1920), margin_v=717, cfg=cfg
    )
    lines = [ln for ln in path.read_text().splitlines() if ln.startswith("Dialogue:")]
    assert len(lines) == 1
    assert lines[0].endswith("hello there world")
    assert "0:00:01.00,0:00:02.45" in lines[0]


# ------------------------------------------------------ caption placement


def blurpad(ratio: float):
    return get_profile("vertical_9_16_blurpad", fps=25, crop_width_ratio=ratio)


def test_blurpad_letterboxes_the_whole_frame_when_nothing_is_cropped():
    # 16:9 fitted into 1080 wide is 608 tall, centred in the 1920-tall frame.
    assert blurpad(1.0).picture_box(*SOURCE) == (656, 608)


def test_cropping_the_sides_makes_the_picture_taller():
    _, full = blurpad(1.0).picture_box(*SOURCE)
    _, cropped = blurpad(0.70).picture_box(*SOURCE)
    assert cropped > full


def test_captions_sit_on_the_picture_not_in_the_blurred_padding():
    """The whole point of positioning against the picture box: captions must
    land on the footage whatever the crop ratio leaves."""
    for ratio in (1.0, 0.85, 0.70, 0.55):
        profile = blurpad(ratio)
        top, height = profile.picture_box(*SOURCE)
        baseline = 1920 - profile.caption_margin_v(*SOURCE, position=V_POSITION)
        assert top < baseline < top + height, f"captions off the picture at ratio {ratio}"


def test_captions_sit_at_the_requested_fraction_of_a_full_frame_profile():
    profile = get_profile("vertical_9_16", fps=25)
    baseline = 1920 - profile.caption_margin_v(*SOURCE, position=V_POSITION)
    assert baseline == pytest.approx(1920 * V_POSITION, abs=1)


def test_captions_read_the_same_size_in_vertical_and_landscape(tmp_path):
    """Font is sized off the short edge, so switching profile does not change
    how big the captions look."""
    vertical = write_ass(
        [make_event()], tmp_path / "v.ass", play_res=(1080, 1920), margin_v=717, cfg=STYLE
    ).read_text()
    landscape = write_ass(
        [make_event()], tmp_path / "l.ass", play_res=(1920, 1080), margin_v=238, cfg=STYLE
    ).read_text()
    size_of = lambda text: text.split(f"Style: Default,{STYLE.font},")[1].split(",")[0]  # noqa: E731
    assert size_of(vertical) == size_of(landscape)


def test_write_ass_skips_empty_events(tmp_path):
    event = CaptionEvent(start=0.0, end=1.0, words=[w(0.0, 0.5, "  "), w(0.5, 1.0, "")])
    path = write_ass([event], tmp_path / "cap.ass", play_res=(1080, 1920), margin_v=717, cfg=STYLE)
    assert not [ln for ln in path.read_text().splitlines() if ln.startswith("Dialogue:")]
