"""Output profiles: how rendered parts are scaled/cropped/normalized.

A profile produces a *video filter chain fragment*: the caller prefixes the
input label and appends the final output label. Every scene of a job goes
through the same profile, so the scene streams share the parameters the
``concat`` filter requires. Chains that need internal labels take a ``tag`` to
keep them unique — several scenes live in one filter graph.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.errors import SlopError

VERTICAL_W = 1080
VERTICAL_H = 1920
BLUR_SIGMA = 40


def resolve_output_fps(
    *, configured_fps: float | None, source_fps: float | None, max_fps: float, fallback_fps: float
) -> float:
    """Choose the output rate without exceeding the delivery cap."""
    return min(configured_fps or source_fps or fallback_fps, max_fps)


@dataclass(frozen=True)
class OutputProfile:
    name: str
    fps: float
    # None => preserve source dimensions.
    out_width: int | None
    out_height: int | None
    # blurpad only: fraction of the source width kept before fitting the picture
    # into the vertical frame. 1.0 = whole frame (letterboxed over the blur);
    # lower = tighter centre crop, bigger picture, more of the sides lost.
    crop_width_ratio: float = 1.0
    # Fraction of the output dimensions used to calculate the blurred
    # background. It is upscaled after blurring; the foreground stays full-res.
    blur_render_scale: float = 0.25

    def video_chain(self, tag: str = "") -> str:
        """Filter fragment for one scene. ``tag`` disambiguates internal labels
        when several scenes are rendered in a single filter graph."""
        fps = f"fps={self.fps:g}"
        if self.name == "preserve":
            # Ensure even dimensions for libx264/yuv420p.
            return f"{fps},scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
        if self.name == "vertical_9_16":
            return (
                f"{fps},crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',"
                f"scale={VERTICAL_W}:{VERTICAL_H},setsar=1,format=yuv420p"
            )
        if self.name == "vertical_9_16_blurpad":
            # Centre-crop the picture, fit it into the frame, and lay it over a
            # blurred copy. The background is deliberately rendered small:
            # full-resolution Gaussian blur spends CPU on detail it removes.
            crop = ""
            if self.crop_width_ratio < 1.0:
                crop = f"crop=trunc(iw*{self.crop_width_ratio:.4f}/2)*2:ih,"
            blur_w = max(2, round(VERTICAL_W * self.blur_render_scale / 2) * 2)
            blur_h = max(2, round(VERTICAL_H * self.blur_render_scale / 2) * 2)
            blur_sigma = BLUR_SIGMA * self.blur_render_scale
            return (
                f"{fps},split[a{tag}][b{tag}];"
                f"[a{tag}]crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',"
                f"scale={blur_w}:{blur_h},gblur=sigma={blur_sigma:g},"
                f"scale={VERTICAL_W}:{VERTICAL_H}[bg{tag}];"
                f"[b{tag}]{crop}scale={VERTICAL_W}:{VERTICAL_H}:"
                f"force_original_aspect_ratio=decrease:force_divisible_by=2[fg{tag}];"
                f"[bg{tag}][fg{tag}]overlay=(W-w)/2:(H-h)/2,"
                "setsar=1,format=yuv420p"
            )
        raise SlopError(f"unknown output profile: {self.name!r}")

    def picture_box(self, source_width: int, source_height: int) -> tuple[int, int]:
        """``(top, height)`` of the actual picture inside the output frame.

        Only blurpad letterboxes; the other profiles fill the frame edge to
        edge. Captions are positioned against this box so they sit on the
        picture rather than in the blur, whatever the crop ratio is.
        """
        out_width, out_height = self.play_res(source_width, source_height)
        if self.name != "vertical_9_16_blurpad":
            return 0, out_height
        cropped_width = max(2, int(source_width * self.crop_width_ratio) // 2 * 2)
        fit = min(out_width / cropped_width, out_height / source_height)
        height = min(out_height, max(2, round(source_height * fit / 2) * 2))
        return (out_height - height) // 2, height

    def caption_margin_v(self, source_width: int, source_height: int, *, position: float) -> int:
        """ASS MarginV (from the frame's bottom) putting the captions'
        baseline ``position`` of the way down the picture."""
        top, height = self.picture_box(source_width, source_height)
        _, out_height = self.play_res(source_width, source_height)
        return max(0, round(out_height - (top + position * height)))

    def play_res(self, source_width: int, source_height: int) -> tuple[int, int]:
        """Resolution to use for ASS PlayResX/Y — what this profile will render
        the source at. ``preserve`` keeps the source size, rounded down to even
        dimensions exactly as its scale filter does."""
        if self.out_width and self.out_height:
            return self.out_width, self.out_height
        return source_width - source_width % 2, source_height - source_height % 2


def get_profile(
    name: str,
    *,
    fps: float,
    crop_width_ratio: float = 1.0,
    blur_render_scale: float = 0.25,
) -> OutputProfile:
    if not 0.1 <= crop_width_ratio <= 1.0:
        raise SlopError(f"crop_width_ratio must be between 0.1 and 1.0, got {crop_width_ratio}")
    if not 0.1 <= blur_render_scale <= 1.0:
        raise SlopError(f"blur_render_scale must be between 0.1 and 1.0, got {blur_render_scale}")
    if name == "preserve":
        return OutputProfile(name=name, fps=fps, out_width=None, out_height=None)
    if name in ("vertical_9_16", "vertical_9_16_blurpad"):
        return OutputProfile(
            name=name,
            fps=fps,
            out_width=VERTICAL_W,
            out_height=VERTICAL_H,
            crop_width_ratio=crop_width_ratio,
            blur_render_scale=blur_render_scale,
        )
    raise SlopError(
        f"unknown output profile: {name!r} "
        "(available: preserve, vertical_9_16, vertical_9_16_blurpad)"
    )
