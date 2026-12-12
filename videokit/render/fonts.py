"""Locates one CJK-capable font without hardcoding a single platform path."""
from __future__ import annotations

import os
from pathlib import Path

CANDIDATES = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/system/fonts/NotoSansCJK-Regular.ttc",
    "/sdcard/OperitDev/fonts/NotoSansCJK-Regular.ttc",
]


def find_font(extra: list[str] | None = None) -> str:
    """Returns the first existing CJK font path; fails loudly instead of drawing tofu."""
    for candidate in list(extra or []) + [p for p in os.environ.get("VIDEOKIT_FONTS", "").split(os.pathsep) if p] + CANDIDATES:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError(
        "no CJK font found; set VIDEOKIT_FONTS to an existing Noto Sans CJK path"
    )


def load(size: int):
    from PIL import ImageFont
    path = find_font()
    try:
        return ImageFont.truetype(path, size, index=0)
    except OSError:
        return ImageFont.truetype(path, size)
