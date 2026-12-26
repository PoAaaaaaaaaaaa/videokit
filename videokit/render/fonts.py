"""Locates CJK-capable faces without hardcoding a single platform path.

Two details matter for how a frame looks:

* **Weight.** Headlines need a real bold face. When the distribution ships the bold
  sibling of the regular file (GitHub's `fonts-noto-cjk` does), it is used as-is;
  otherwise everything falls back to the regular face.
* **Region.** A `.ttc` packs several regional cuts and index 0 is the Japanese one.
  Its glyph shapes differ from Simplified Chinese for a handful of everyday
  characters, so the Simplified Chinese face is selected by name.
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

_FACES: dict[str, tuple[str, int]] = {}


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


def load(size: int, weight: str = "regular"):
    """Returns a cached face at `size`; `weight` is "regular" or "bold"."""
    return _font(max(1, int(size)), weight)
