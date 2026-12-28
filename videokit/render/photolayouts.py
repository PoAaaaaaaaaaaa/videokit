"""Documentary photographs, asymmetric spreads and uncropped original plates."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from . import layouts
from .grid import Grid
from .layouts import ACCENT, CREAM, INK, INK_SOFT, MIST, OCHRE, PAPER, SEA, WHITE, block, _accent_bar, _rule
from .photo import PhotoLayer, horizontal_mask, load_source, vertical_mask


@dataclass
class PhotoComposition:
    """Everything a photo scene needs except the moving crop itself."""

    base: Image.Image | None
    overlay: Image.Image
    target: tuple[int, int, int, int]
    layer: PhotoLayer
    shade: Image.Image | None = None  # static bottom scrim baked over moving photo


def _focus(scene) -> tuple[float, float]:
    focus = getattr(scene, "photo_focus", None) or [0.5, 0.45]
    try:
        return (min(1.0, max(0.0, float(focus[0]))), min(1.0, max(0.0, float(focus[1]))))
    except (TypeError, ValueError, IndexError):
        return (0.5, 0.45)


def _motion(name: str | None) -> dict:
    """Gentle, cinematic motion presets — small amplitude so subjects never swim."""
    motion = str(name or "zoom_in")
    if motion == "zoom_out":
        return {"zoom_from": 1.085, "zoom_to": 1.03, "drift": (0.0, 0.0)}
    if motion == "pan_left":
        return {"zoom_from": 1.09, "zoom_to": 1.09, "drift": (-0.05, 0.0)}
    if motion == "pan_right":
        return {"zoom_from": 1.09, "zoom_to": 1.09, "drift": (0.05, 0.0)}
    if motion == "pan_up":
        return {"zoom_from": 1.09, "zoom_to": 1.09, "drift": (0.0, -0.04)}
    if motion == "pan_down":
        return {"zoom_from": 1.09, "zoom_to": 1.09, "drift": (0.0, 0.04)}
    if motion == "still":
        return {"zoom_from": 1.0, "zoom_to": 1.0, "drift": (0.0, 0.0)}
    return {"zoom_from": 1.025, "zoom_to": 1.085, "drift": (0.0, 0.0)}


def _soft_shadow(base: Image.Image, box: tuple[int, int, int, int]) -> None:
    x, y, w, h = box
    pad = max(10, round(min(base.size) * .018))
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rectangle((x + pad // 2, y + pad // 2, x + w + pad // 2, y + h + pad // 2), fill=(18, 26, 32, 68))
    layer = layer.filter(ImageFilter.GaussianBlur(pad * .55))
    base.paste(layer, (0, 0), layer)


def build(name: str, grid: Grid, scene, *, index: int, total: int,
          photo_path: Path, sources: str = "") -> PhotoComposition:
    src = load_source(Path(photo_path))
    w, h = grid.width, grid.height
    focus = _focus(scene)
    motion = _motion(getattr(scene, "photo_motion", "zoom_in"))
    clean = bool(getattr(scene, "photo_clean", False))
    title = "" if clean and name in ("photo_full", "photo_split", "photo_plate") else scene.on_screen
    credit = getattr(scene, "photo_credit", "") or ""
    label = getattr(scene, "photo_label", "") or ""
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    base = None

    # One consistent subtitle treatment: a quiet dark falloff along the bottom edge,
    # always UNDER text and credits, never painted over them.
    bottom_scrim = Image.new("RGBA", (w, h), (10, 17, 24, 255))
    bottom_scrim.putalpha(vertical_mask(w, h, .74, .90, 0, 158, gamma=1.25))

    if name == "photo_plate":
        base = Image.new("RGB", (w, h), PAPER)
        # Landscape screenshots get a wide stage; tall/square images sit left with text on right.
        src_aspect = src.width / max(1, src.height)
        if src_aspect >= 1.32:
            box_x, box_y, box_w, box_h = .042, .085, .665, .635
            tx, tw = .725, .242
            text_align = "left"
        else:
            box_x, box_y, box_w, box_h = .048, .075, .565, .665
            tx, tw = .652, .300
            text_align = "left"
        fitted = ImageOps.contain(src, (round(box_w * w), round(box_h * h)), Image.Resampling.LANCZOS)
        px = round(box_x * w + (box_w * w - fitted.width) / 2)
        py = round(box_y * h + (box_h * h - fitted.height) / 2)
        target = (px, py, fitted.width, fitted.height)
        _soft_shadow(base, target)
        # Soft blurred echo of the photograph behind it is avoided: clean paper only.
        motion = _motion("still")
        d = ImageDraw.Draw(overlay)
        _accent_bar(d, grid, tx, .155, .045, ACCENT)
        block(d, grid, title, (tx, .205, tw, .23 if src_aspect >= 1.32 else .25), .066 if src_aspect >= 1.32 else .074,
              INK, family="serif", rows=3, align=text_align, leading=1.24)
        if label and label != title:
            block(d, grid, label, (tx, .46 if src_aspect >= 1.32 else .49, tw, .12), .028,
                  INK_SOFT, family="sans", weight="regular", rows=3, align=text_align)
        if credit:
            _rule(d, grid, tx, .635 if src_aspect >= 1.32 else .68, tx + .06, .635 if src_aspect >= 1.32 else .68, '#c9c0b0')
            block(d, grid, credit, (tx, (.635 if src_aspect >= 1.32 else .67), tw, .08), .023,
                  INK_SOFT, family="sans", weight="regular", rows=2, align=text_align)

    elif name == "photo_split":
        # Magazine spread: full-height photograph on the left, warm paper column on the right.
        base = Image.new("RGB", (w, h), PAPER)
        target = (0, 0, round(w * .545), h)
        overlay = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(overlay)
        # Vermilion hairline at the seam, plus a clean rule under the headline.
        d.rectangle((target[2], 0, target[2] + max(2, round(grid.unit * .003)), h), fill=ACCENT)
        if label and label != title:
            block(d, grid, label, (.592, .155, .355, .085), .030, ACCENT, family="sans", weight="bold", rows=2)
        # Gentle dark gradient at bottom-left over the photo edge so subtitles spanning
        # the seam stay crisp against the dark outline without a heavy band.
        scrim = Image.new('RGBA', (w, h), (8, 14, 20, 0))
        sm = vertical_mask(w, h, .80, .96, 0, 120, gamma=1.2)
        sm_r = Image.new('L', (w, h), 0)
        # Only apply over the photo column (left of seam).
        sm_r.paste(sm.crop((0, 0, target[2], h)), (0, 0))
        scrim.putalpha(sm_r)
        overlay = Image.alpha_composite(scrim, overlay)
        d = ImageDraw.Draw(overlay)
        block(d, grid, title, (.592, .255, .355, .30), .076, INK, family="serif", rows=3, leading=1.24)
        _rule(d, grid, .592, .595, .662, .595, '#c4bbae', thick=.002)
        if credit:
            block(d, grid, credit, (.592, .615, .355, .075), .022, INK_SOFT, family="sans",
                  weight="regular", rows=2)

    else:
        # photo_full (and photo cover): the photograph is the hero; type stays out of its way.
        target = (0, 0, w, h)
        # Put type on the emptier horizontal side and vertically away from the focus point.
        right = focus[0] < .45
        low_focus = focus[1] > .56
        x = .575 if right else .068
        align = "right" if right else "left"
        mask = horizontal_mask(w, h, 0.0, .64, 228 if title else 0, 0, gamma=1.3)
        if right:
            mask = ImageOps.mirror(mask)
        side = Image.new("RGBA", (w, h), (7, 14, 21, 255))
        side.putalpha(mask)
        overlay = Image.alpha_composite(side, bottom_scrim)
        d = ImageDraw.Draw(overlay)
        if title:
            ty = .14 if low_focus else .28
            th = .31
            # A short accent bar anchors the headline like a documentary caption block.
            bx = x if align == "left" else x + .365 - .044
            d.rectangle((round(bx * w), round((ty - .04) * h), round((bx + .044) * w), round((ty - .04) * h + grid.unit * .007)), fill=OCHRE)
            block(d, grid, title, (x, ty, .365, th), .076, CREAM, family="serif", rows=3,
                  align=align, leading=1.24, stroke=1)
        if credit:
            block(d, grid, credit, (.068, .712, .52, .045), .021, (236, 239, 240), family="sans",
                  weight="regular", rows=1)

    # Thin hairline around fitted plates so white screenshots never dissolve into paper.
    if name == "photo_plate":
        d = ImageDraw.Draw(overlay)
        d.rectangle((target[0] - 1, target[1] - 1, target[0] + target[2], target[1] + target[3]),
                    outline="#c8c0b2", width=max(1, round(grid.unit * .0013)))

    layer = PhotoLayer(src, target[2:], focus, **motion)
    return PhotoComposition(base, overlay, target, layer)
