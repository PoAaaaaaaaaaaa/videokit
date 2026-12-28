"""Photographic plates: source loading, focal crops, Ken Burns motion and scrims.

A photo scene is composed from a real image the assistant chose on the web. This
module owns the picture itself: decoding, EXIF rotation, a size guard, the focal
crop around the subject the writer picked, and the slow eased camera move that
keeps a still photo alive on screen.

Motion is deterministic: every frame computes its crop from the scene clock, so
two renders of the same timeline produce identical frames. Layouts that put type
on top of the plate live in ``photolayouts.py``.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

MAX_SOURCE_SIDE = 2400
MIN_SOURCE_SIDE = 360
BICUBIC = getattr(Image, "Resampling", Image).BICUBIC


class PhotoError(RuntimeError):
    """Raised when a photo cannot be decoded or is too small to use."""


def clamp(value: float, low: float, high: float) -> float:
    if high < low:
        return low
    return max(low, min(high, value))


def ease(t: float) -> float:
    """Smoothstep: zero velocity at both ends, so a move starts and lands gently."""
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def load_source(path: Path) -> Image.Image:
    """Decodes one photo as upright RGB, capped so per-frame resizes stay cheap."""
    path = Path(path)
    if not path.is_file():
        raise PhotoError(f"photo not found: {path.name}")
    try:
        with Image.open(path) as handle:
            image = ImageOps.exif_transpose(handle)
            image = image.convert("RGB")
    except Exception as error:  # noqa: BLE001 - report the concrete decode failure
        raise PhotoError(f"photo unreadable ({path.name}): {error}") from error
    if min(image.size) < MIN_SOURCE_SIDE:
        raise PhotoError(f"photo too small ({image.size[0]}x{image.size[1]}): {path.name}")
    longest = max(image.size)
    if longest > MAX_SOURCE_SIDE:
        ratio = MAX_SOURCE_SIDE / longest
        image = image.resize((max(1, int(image.size[0] * ratio)),
                              max(1, int(image.size[1] * ratio))), BICUBIC)
    return image


class PhotoLayer:
    """One source image shown in a target box with a slow, eased camera move.

    ``focus`` is the subject the writer pointed at, in normalised source
    coordinates. The crop always contains it and never leaves the image, so a
    wide photo of a chip on the right of a board keeps the chip in frame while
    the camera drifts.
    """

    def __init__(self, source: Image.Image, target: tuple[int, int],
                 focus: tuple[float, float] = (0.5, 0.45),
                 zoom_from: float = 1.045, zoom_to: float = 1.095,
                 drift: tuple[float, float] = (0.0, 0.0)):
        self.source = source
        self.target = target
        self.focus = (clamp(float(focus[0]), 0.0, 1.0), clamp(float(focus[1]), 0.0, 1.0))
        self.zoom_from = max(1.0, float(zoom_from))
        self.zoom_to = max(1.0, float(zoom_to))
        self.drift = drift
        iw, ih = source.size
        self.aspect = target[0] / max(1, target[1])
        # The largest crop of the source with the target aspect, at zoom 1.
        base_w = min(float(iw), ih * self.aspect)
        self.base_w = max(1.0, base_w)
        self.base_h = self.base_w / self.aspect

    def _crop(self, zoom: float, centre: tuple[float, float]):
        iw, ih = self.source.size
        cw = self.base_w / zoom
        ch = self.base_h / zoom
        cx = centre[0] * iw
        cy = centre[1] * ih
        cx = clamp(cx, cw / 2.0, iw - cw / 2.0)
        cy = clamp(cy, ch / 2.0, ih - ch / 2.0)
        return (cx - cw / 2.0, cy - ch / 2.0, cx + cw / 2.0, cy + ch / 2.0)

    def frame(self, t: float, target: tuple[int, int] | None = None) -> Image.Image:
        """Renders the moving crop at normalised scene time ``t`` (0..1)."""
        e = ease(t)
        zoom = self.zoom_from + (self.zoom_to - self.zoom_from) * e
        centre = (clamp(self.focus[0] + self.drift[0] * (e - 0.5), 0.0, 1.0),
                  clamp(self.focus[1] + self.drift[1] * (e - 0.5), 0.0, 1.0))
        resample = getattr(self, "resample", None) or BICUBIC
        return self.source.resize(target or self.target, resample,
                                  box=self._crop(zoom, centre))

    def still(self, size: tuple[int, int], zoom: float = 1.0,
              centre: tuple[float, float] | None = None) -> Image.Image:
        """A single cover crop at one zoom, used by covers and thumbnails."""
        return self.source.resize(size, BICUBIC,
                                  box=self._crop(zoom, centre or self.focus))


# ------------------------------------------------------------------ gradient masks


def vertical_mask(width: int, height: int, top: float, bottom: float,
                  alpha_top: int, alpha_bottom: int, gamma: float = 1.0) -> Image.Image:
    """L mask: vertical alpha ramp from ``top`` to ``bottom`` (frame fractions).

    Above ``top`` the ramp keeps ``alpha_top``; below ``bottom`` it keeps
    ``alpha_bottom``. Used for the scrim under the headline and the shade behind
    the masthead, so white type keeps contrast on any photo.
    """
    mask = Image.new("L", (max(1, width), max(1, height)), 0)
    draw = ImageDraw.Draw(mask)
    y0 = int(round(height * top))
    y1 = int(round(height * bottom))
    span = max(1, y1 - y0)
    if y0 > 0 and alpha_top > 0:
        draw.rectangle([0, 0, width, min(height, y0)], fill=alpha_top)
    for y in range(max(0, y0), min(height, y1 + 1)):
        f = ((y - y0) / span) ** gamma
        alpha = int(round(alpha_top + (alpha_bottom - alpha_top) * f))
        draw.line([(0, y), (width, y)], fill=max(0, min(255, alpha)))
    if y1 < height and alpha_bottom > 0:
        draw.rectangle([0, y1, width, height], fill=alpha_bottom)
    return mask


def horizontal_mask(width: int, height: int, left: float, right: float,
                    alpha_left: int, alpha_right: int, gamma: float = 1.0) -> Image.Image:
    """L mask: horizontal alpha ramp, for a text column over a photo edge."""
    mask = Image.new("L", (max(1, width), max(1, height)), 0)
    draw = ImageDraw.Draw(mask)
    x0 = int(round(width * left))
    x1 = int(round(width * right))
    span = max(1, x1 - x0)
    if x0 > 0 and alpha_left > 0:
        draw.rectangle([0, 0, min(width, x0), height], fill=alpha_left)
    for x in range(max(0, x0), min(width, x1 + 1)):
        f = ((x - x0) / span) ** gamma
        alpha = int(round(alpha_left + (alpha_right - alpha_left) * f))
        draw.line([(x, 0), (x, height)], fill=max(0, min(255, alpha)))
    if x1 < width and alpha_right > 0:
        draw.rectangle([x1, 0, width, height], fill=alpha_right)
    return mask
