from app.media.silence import parse_silencedetect

SAMPLE_STDERR = """
[silencedetect @ 0x55a1] silence_start: 5.013
[silencedetect @ 0x55a1] silence_end: 9.003 | silence_duration: 3.99
[silencedetect @ 0x55a1] silence_start: 13.013
[silencedetect @ 0x55a1] silence_end: 17.003 | silence_duration: 3.99
"""


def test_parse_basic():
    intervals = parse_silencedetect(SAMPLE_STDERR, total_duration=40.0)
    assert [(iv.start, iv.end) for iv in intervals] == [(5.013, 9.003), (13.013, 17.003)]


def test_unterminated_trailing_silence_uses_total_duration():
    stderr = "silence_start: 35.5\n"
    intervals = parse_silencedetect(stderr, total_duration=40.0)
    assert [(iv.start, iv.end) for iv in intervals] == [(35.5, 40.0)]


def test_unterminated_without_duration_is_dropped():
    assert parse_silencedetect("silence_start: 35.5\n") == []


def test_negative_start_is_clamped():
    stderr = "silence_start: -0.023\nsilence_end: 1.5 | silence_duration: 1.523\n"
    intervals = parse_silencedetect(stderr, total_duration=40.0)
    assert intervals[0].start == 0.0
    assert intervals[0].end == 1.5


def test_end_clamped_to_total_duration():
    stderr = "silence_start: 38.0\nsilence_end: 45.0 | silence_duration: 7.0\n"
    intervals = parse_silencedetect(stderr, total_duration=40.0)
    assert intervals[0].end == 40.0


def test_adjacent_intervals_are_merged():
    stderr = (
        "silence_start: 5.0\nsilence_end: 6.0 | silence_duration: 1.0\n"
        "silence_start: 6.02\nsilence_end: 8.0 | silence_duration: 1.98\n"
    )
    intervals = parse_silencedetect(stderr, total_duration=40.0)
    assert [(iv.start, iv.end) for iv in intervals] == [(5.0, 8.0)]


def test_empty_output():
    assert parse_silencedetect("no silence here", total_duration=40.0) == []
