"""Commentary placement: every narration is a lead-in to a selected scene."""

from pathlib import Path

import pytest

from app.services.placement import OverlayRequest, layout_overlays

TTS = Path("tts.wav")
PAD = 0.3


def req(anchor: int, tts_s: float) -> OverlayRequest:
    return OverlayRequest(anchor=anchor, text=f"n{anchor}", tts_path=TTS, tts_duration=tts_s)


def layout(
    scene_start: float,
    scene_end: float,
    requests,
    *,
    available_start: float = 0.0,
    pad: float = PAD,
):
    return layout_overlays(
        scene_position=1,
        scene_start=scene_start,
        scene_end=scene_end,
        available_start=available_start,
        requests=requests,
        pad_s=pad,
    )


def test_commentary_borrows_footage_immediately_before_the_scene():
    result = layout(80.0, 100.0, [req(0, 7.0)], available_start=40.0, pad=0.0)

    assert result.clip_start == pytest.approx(73.0)
    (overlay,) = result.overlays
    assert overlay.overlay_start == pytest.approx(73.0)
    assert overlay.overlay_end == pytest.approx(80.0)
    assert overlay.fallback_used is None


def test_close_previous_scene_freezes_the_whole_commentary_lead_in():
    result = layout(80.0, 100.0, [req(1, 7.0)], available_start=75.0, pad=0.0)

    assert result.clip_start == pytest.approx(80.0)
    (overlay,) = result.overlays
    assert overlay.overlay_start == pytest.approx(73.0)
    assert overlay.overlay_end == pytest.approx(80.0)
    assert overlay.fallback_used == "freeze_frame"


def test_commentary_at_the_beginning_freezes_instead_of_partially_borrowing():
    result = layout(8.0, 15.0, [req(0, 15.0)], pad=0.0)

    assert result.clip_start == pytest.approx(8.0)
    (overlay,) = result.overlays
    assert overlay.overlay_start == pytest.approx(-7.0)
    assert overlay.overlay_end == pytest.approx(8.0)
    assert overlay.fallback_used == "freeze_frame"


def test_commentaries_converging_on_one_scene_stack_before_it_in_anchor_order():
    result = layout(
        100.0,
        140.0,
        [req(2, 6.0), req(0, 5.0)],
        available_start=80.0,
    )

    assert result.clip_start == pytest.approx(88.4)
    assert [(o.anchor, o.overlay_start, o.overlay_end) for o in result.overlays] == [
        (0, pytest.approx(88.4), pytest.approx(93.7)),
        (2, pytest.approx(93.7), pytest.approx(100.0)),
    ]


def test_padding_follows_tts_and_stays_before_the_scene():
    result = layout(20.0, 30.0, [req(0, 2.0)], available_start=10.0, pad=0.5)

    assert result.clip_start == pytest.approx(17.5)
    assert result.overlays[0].overlay_start == pytest.approx(17.5)
    assert result.overlays[0].overlay_end == pytest.approx(20.0)


def test_scene_without_requests_gets_no_overlays():
    result = layout(100.0, 130.0, [], available_start=80.0)
    assert result.clip_start == pytest.approx(100.0)
    assert result.overlays == []
