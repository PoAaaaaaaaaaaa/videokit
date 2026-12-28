"""Locates CJK sans and serif faces without hardcoding a single platform path.

Headlines and numerals prefer a real Song/Ming serif face (Noto Serif CJK SC) for a
printed magazine feel; captions and dense labels use Noto Sans CJK SC. When a
distribution ships only Sans (minimal containers), every display call falls back
to Sans Bold cleanly instead of raising or drawing tofu.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

CANDIDATES = [
    "/usr/share/fonts/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/sdcard/OperitDev/fonts/NotoSansCJK-Regular.ttc",
]

SERIF_BOLD_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
    "/usr/share/fonts/noto/NotoSerifCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSerifCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSerifCJK-Bold.ttc",
    "/system/fonts/NotoSerifCJK-Bold.ttc",
]

SERIF_REGULAR_CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc",
    "/system/fonts/NotoSerifCJK-Regular.ttc",
]

_FACES: dict[str, tuple[str, int]] = {}


def _first_existing(candidates: list[str]) -> str | None:
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def find_font(extra: list[str] | None = None) -> str:
    """Returns the first existing CJK font path; fails loudly instead of drawing tofu."""
    for candidate in list(extra or []) + [p for p in os.environ.get("VIDEOKIT_FONTS", "").split(os.pathsep) if p] + CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError(
        "no CJK font found; set VIDEOKIT_FONTS to an existing Noto Sans CJK path"
    )


def _bold_sibling(path: str) -> str:
    """The bold file that belongs to a regular one, when the system ships it."""
    stem, dot, suffix = path.rpartition(".")
    if not dot:
        return path
    for regular, bold in (("-Regular", "-Bold"), ("-regular", "-bold"), ("Regular", "Bold")):
        if regular in stem:
            candidate = stem.replace(regular, bold) + dot + suffix
            if Path(candidate).is_file():
                return candidate
    return path


def _face(path: str) -> tuple[str, int]:
    """Picks the Simplified Chinese face inside a collection; cached per path."""
    cached = _FACES.get(path)
    if cached is not None:
        return cached
    from PIL import ImageFont

    chosen = (path, 0)
    for index in range(16):
        try:
            font = ImageFont.truetype(path, 32, index=index)
        except OSError:
            break
        family = font.getname()[0]
        if "Mono" in family:
            break
        if family.endswith("SC"):
            chosen = (path, index)
            break
    _FACES[path] = chosen
    return chosen


@lru_cache(maxsize=512)
def _font(size: int, weight: str):
    from PIL import ImageFont

    regular = find_font()
    path = _bold_sibling(regular) if weight == "bold" else regular
    path, index = _face(path)
    try:
        return ImageFont.truetype(path, size, index=index)
    except OSError:
        return ImageFont.truetype(path, size)


@lru_cache(maxsize=512)
def _serif(size: int, weight: str):
    from PIL import ImageFont

    if weight == "bold":
        custom = os.environ.get("VIDEOKIT_SERIF_FONT", "")
        path = _first_existing(([custom] if custom else []) + SERIF_BOLD_CANDIDATES)
    else:
        custom = os.environ.get("VIDEOKIT_SERIF_FONT", "")
        candidates = ([custom] if custom else []) + SERIF_REGULAR_CANDIDATES
        path = _first_existing(candidates)
    if not path:
        return _font(size, weight)
    path, index = _face(path)
    try:
        return ImageFont.truetype(path, size, index=index)
    except OSError:
        return _font(size, weight)


def load(size: int, weight: str = "regular", family: str = "sans"):
    """Returns a cached face at `size`.

    weight: "regular" or "bold"; family: "sans" or "serif" ("display" aliases serif).
    """
    if family in ("serif", "display"):
        return _serif(max(1, int(size)), weight)
    return _font(max(1, int(size)), weight)
