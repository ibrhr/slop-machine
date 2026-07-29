"""ASS subtitle generation for short-form captions.

Renders caption events as ASS dialogue lines. With
``highlight_active_word`` each word gets its own dialogue line in which the
active word is colored with the highlight color and the rest with the
primary color — the classic short-form "current word lights up" look.
"""

from __future__ import annotations

from pathlib import Path

from app.config import SubtitlesSettings
from app.services.captions import CaptionEvent

_STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
    "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
    "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
)

_STYLE_LINE = (
    "Style: Default,{font},{font_size},{primary},{secondary},{outline},&H00000000,"
    "-1,0,0,0,100,100,0,0,1,{outline_w},{shadow},{alignment},"
    "{margin_h},{margin_h},{margin_v},1"
)

# Side margins as a fraction of frame width — captions must never touch the edge.
_MARGIN_H_RATIO = 0.07

_ASS_HEADER = (
    """[Script Info]
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
"""
    + _STYLE_FORMAT
    + "\n"
    + _STYLE_LINE
    + """

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
)


def format_ass_timestamp(seconds: float) -> str:
    """ASS timestamp: h:mm:ss.cc (centiseconds)."""
    total_cs = max(0, round(seconds * 100))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def ass_escape(text: str) -> str:
    """Make a word safe for an ASS dialogue line."""
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _highlight_line(words: list[str], active: int, cfg: SubtitlesSettings) -> str:
    parts: list[str] = []
    for i, word in enumerate(words):
        if i == active:
            parts.append(f"{{\\1c{cfg.highlight_color}&}}{word}{{\\1c{cfg.primary_color}&}}")
        else:
            parts.append(word)
    return " ".join(parts)


def write_ass(
    events: list[CaptionEvent],
    path: Path,
    *,
    play_res: tuple[int, int],
    margin_v: int,
    cfg: SubtitlesSettings,
) -> Path:
    # Sized off the short edge so vertical and landscape read the same.
    font_size = max(8, round(min(play_res) * cfg.font_size_ratio))
    lines = [
        _ASS_HEADER.format(
            play_res_x=play_res[0],
            play_res_y=play_res[1],
            font=cfg.font,
            font_size=font_size,
            primary=cfg.primary_color,
            secondary=cfg.highlight_color,
            outline=cfg.outline_color,
            outline_w=cfg.outline,
            shadow=cfg.shadow,
            alignment=cfg.alignment,
            margin_h=round(play_res[0] * _MARGIN_H_RATIO),
            margin_v=margin_v,
        )
    ]

    for event in events:
        escaped = [ass_escape(w.text) for w in event.words]
        if not any(escaped):
            continue
        if cfg.highlight_active_word and len(escaped) > 1:
            for k, word in enumerate(event.words):
                if not escaped[k]:
                    continue
                line_start = max(word.start, event.start)
                if k + 1 < len(event.words):
                    line_end = min(event.words[k + 1].start, event.end)
                else:
                    line_end = event.end
                line_end = max(line_end, line_start + 0.01)
                text = _highlight_line(escaped, k, cfg)
                lines.append(
                    f"Dialogue: 0,{format_ass_timestamp(line_start)},"
                    f"{format_ass_timestamp(line_end)},Default,,0,0,0,,{text}"
                )
        else:
            text = " ".join(w for w in escaped if w)
            lines.append(
                f"Dialogue: 0,{format_ass_timestamp(event.start)},"
                f"{format_ass_timestamp(event.end)},Default,,0,0,0,,{text}"
            )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
