"""Output-profile delivery policies."""

from app.media.profiles import resolve_output_fps


def test_high_source_frame_rates_are_capped_for_short_form_delivery():
    assert (
        resolve_output_fps(
            configured_fps=None,
            source_fps=60.0,
            max_fps=30.0,
            fallback_fps=25.0,
        )
        == 30.0
    )


def test_source_frame_rates_below_the_cap_are_preserved():
    assert (
        resolve_output_fps(
            configured_fps=None,
            source_fps=23.976,
            max_fps=30.0,
            fallback_fps=25.0,
        )
        == 23.976
    )
