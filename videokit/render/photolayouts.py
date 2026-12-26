"""Photographic compositions: a real image on the same grid as the type.

Three ways a photo earns its place in a knowledge cut:

* **photo_full** — the image fills the frame and the headline sits in a scrim at
  the lower left. Used when the picture *is* the subject: a chip, a machine, a
  place, a person.
* **photo_split** — the photo takes the left column, the reading column gets the
  paper ground, the headline and numbered keywords. Used for naming and detail.
* **photo_plate** — the photo is framed like a magazine plate on the paper ground,
  headline beside it. Used for evidence, comparison and recap.

Every composition returns a `PhotoComposition`: where the moving photo goes, what
static ground sits under it, and one RGBA overlay with scrims, type, rules and the
credit line. The renderer resizes the photo per frame and pastes the cached overlay
over it, so motion costs one resize and one alpha paste — no re-layout per frame.

A credit line is mandatory design, not decoration: a sourced image says where it
came from in small type, the way a magazine caption does.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from . import layouts
from .grid import Grid, rule
from .palette import ACCENT, DEEP, HAIRLINE, INK, MIST, MUTED, NIGHT, PAPER, WASH
from .photo import PhotoLayer, horizontal_mask, load_source, vertical_mask

SCRIM = (7, 11, 20)


@dataclass
class PhotoComposition:
    """Everything a photo scene needs except the moving crop itself."""

    base: Image.Image | None            # RGB frame under the photo, or None for full bleed
    overlay: Image.Image                # RGBA frame drawn over the photo
    target: tuple[int, int, int, int]   # x, y, width, height of the photo window
    layer: PhotoLayer


def _font(size: int, weight: str = "regular"):
    return layouts._font(size, weight)


def _pill_top(grid: Grid) -> int:
    """Top edge of the caption pill, measured rather than guessed.

    The band is anchored to the caption row and grows upward by up to two lines;
    anything that must not be covered (a headline, a credit) is placed above this.
    """
    return grid.caption_top - int(round(grid.unit * 0.118))


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _credit(scene, limit: int = 46) -> str:
    """The small line under or beside a photo: source and author, never a long URL."""
    parts = [part.strip() for part in (scene.photo_credit or "").split("·") if part.strip()]
    raw = " · ".join(dict.fromkeys(parts))
    if not raw:
        return ""
    cleaned = raw.replace("https://", "").replace("http://", "").replace("www.", "")
    return _clip(cleaned, limit)


def _masthead(draw: ImageDraw.ImageDraw, grid: Grid, index: int, total: int, *, dark: bool,
              x0: int | None = None, x1: int | None = None) -> None:
    """Mark, series name and counter on the grid. Same rhythm as the typographic chrome."""
    left = grid.margin if x0 is None else x0
    right = (grid.width - grid.margin) if x1 is None else x1
    ink = PAPER if dark else INK
    quiet = (206, 214, 228) if dark else MUTED
    face = _font(max(grid.scale.micro, 13), "bold")
    counter = _font(max(grid.scale.micro, 13), "regular")
    y = int(round(grid.unit * 0.058))
    mark = max(8, int(round(grid.unit * 0.011)))
    draw.rectangle([left, y + face.size // 3, left + mark, y + face.size // 3 + mark], fill=ACCENT)
    layouts.draw_text(draw, face, left + mark + grid.gap(0.7), y, "知识速览", ink)
    label = f"{index:02d} / {total:02d}"
    layouts.draw_text(draw, counter, right - int(counter.size * 3.0), y, label, quiet)
    draw.line([(left, grid.rule_y), (right, grid.rule_y)],
              fill=(255, 255, 255, 90) if dark else HAIRLINE,
              width=max(1, int(grid.unit * 0.0018)))


def _scrim_full(width: int, height: int) -> Image.Image:
    """Dark shade at the top for the masthead and a deep one at the foot for the headline."""
    layer = Image.new("RGBA", (width, height), (*SCRIM, 0))
    top = vertical_mask(width, height, 0.0, 0.20, 168, 0, gamma=1.3)
    bottom = vertical_mask(width, height, 0.34, 0.88, 0, 244, gamma=1.6)
    layer.paste((*SCRIM, 255), (0, 0), top)
    layer.paste((*SCRIM, 255), (0, 0), bottom)
    return layer


def _scene_credit(scene) -> str:
    return _credit(scene)


def _eyebrow_for(scene) -> str:
    label = str(getattr(scene, "photo_label", "") or "").strip()
    if label:
        return _clip(label, 26)
    keywords = list(getattr(scene, "keywords", None) or [])
    return _clip(keywords[0], 26) if keywords else "实拍"


def photo_full(grid: Grid, scene, *, index: int, total: int, photo: Image.Image,
               sources: str = "") -> PhotoComposition:
    """Full-bleed photo with the headline set into the lower scrim."""
    width, height = grid.width, grid.height
    overlay = _scrim_full(width, height)
    draw = ImageDraw.Draw(overlay, "RGBA")
    _masthead(draw, grid, index, total, dark=True)

    ink = (255, 255, 255, 255)
    soft = (226, 232, 242, 232)
    body_span = grid.body_bottom - grid.body_top

    label = _eyebrow_for(scene)
    label_face, label_lines, label_lead = layouts.fit(
        label, grid, int(grid.content_width * 0.70), grid.scale.micro * 1.5,
        max(grid.scale.micro, 15), 13, weight="bold", max_lines=1, leading=1.25
    )
    head_width = int(grid.content_width * (0.90 if not grid.portrait else 0.94))
    start = int(grid.scale.display * (2.05 if not grid.portrait else 1.9))
    font, lines, lead = layouts.fit(scene.on_screen, grid, head_width, int(body_span * 0.44),
                                    start, max(grid.scale.lead, 42), weight="bold",
                                    max_lines=2, leading=1.18)

    chips = [word for word in (scene.keywords or []) if word][:3]
    chip_face = _font(grid.scale.body)
    chip_lead = int(chip_face.size * 1.35)

    gap_a = grid.gap(1.4)
    gap_b = grid.gap(1.2)
    rule_h = max(3, int(grid.unit * 0.006))
    block = (label_lead + gap_a + layouts.lines_height(lines, lead) + gap_b + rule_h)
    if chips:
        block += gap_b + chip_lead
    bottom = min(grid.body_bottom, _pill_top(grid) - grid.gap(1.2))
    y = bottom - block

    layouts.draw_lines(draw, label_face, label_lines, grid.margin, y, ACCENT, label_lead)
    y += label_lead + gap_a
    y = layouts.draw_lines(draw, font, lines, grid.margin, y, ink, lead)
    y += gap_b
    draw.rectangle([grid.margin, y, grid.margin + int(grid.unit * 0.095), y + rule_h], fill=ACCENT)
    y += rule_h + gap_b
    if chips:
        text = "   ·   ".join(chips)
        layouts.draw_text(draw, chip_face, grid.margin, y + int(chip_face.size * 0.15), text, soft)

    credit = _scene_credit(scene)
    if credit:
        # Under the counter, right aligned: a magazine photo credit. At the foot it
        # would sit in the subtitle's space, which reads as a collision.
        cface = _font(max(grid.scale.micro, 12))
        cw = int(draw.textlength(credit, font=cface))
        layouts.draw_text(draw, cface, width - grid.margin - cw,
                          grid.rule_y + grid.gap(1.6), credit, (226, 232, 242, 205))

    target = (0, 0, width, height)
    layer = PhotoLayer(photo, (width, height), focus=_focus(scene), **_motion(scene.photo_motion))
    return PhotoComposition(base=None, overlay=overlay, target=target, layer=layer)


def photo_split(grid: Grid, scene, *, index: int, total: int, photo: Image.Image,
                sources: str = "") -> PhotoComposition:
    """Photo column on the left, paper reading column on the right (stacked in portrait)."""
    width, height = grid.width, grid.height
    base = Image.new("RGB", (width, height), PAPER)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    if grid.portrait:
        photo_rect = (0, 0, width, int(height * 0.46))
        panel_x = grid.margin
        panel_w = grid.content_width
        top = photo_rect[3] + grid.gap(3.0)
        col_bottom = grid.body_bottom
    else:
        panel_edge = int(width * 0.545)
        photo_rect = (0, 0, panel_edge, height)
        panel_x = panel_edge + int(grid.unit * 0.072)
        panel_w = width - grid.margin - panel_x
        top = grid.body_top + int(grid.unit * 0.012)
        col_bottom = grid.body_bottom

    # Seam: an accent strip reads as a designed edge, not an accident.
    if grid.portrait:
        draw.rectangle([0, photo_rect[3] - 5, width, photo_rect[3]], fill=ACCENT)
    else:
        draw.rectangle([photo_rect[2] - 5, 0, photo_rect[2], height], fill=ACCENT)

    # Masthead lives in the reading column, where the ink is dark on paper.
    _masthead(draw, grid, index, total, dark=False, x0=panel_x, x1=width - grid.margin)

    y = top
    label = _eyebrow_for(scene)
    label_face, label_lines, label_lead = layouts.fit(
        label, grid, panel_w, grid.scale.micro * 1.6, max(grid.scale.micro, 15), 13,
        weight="bold", max_lines=1, leading=1.25
    )
    layouts.draw_lines(draw, label_face, label_lines, panel_x, y, ACCENT, label_lead)
    y += label_lead + grid.gap(1.6)

    words = [word for word in (scene.keywords or []) if word][:4]
    item_face = _font(int(grid.scale.body * 1.02))
    item_lead = int(item_face.size * 1.42)
    row_gap = grid.gap(0.7)
    rows_h = len(words) * item_lead + max(0, len(words) - 1) * row_gap if words else 0

    credit = _scene_credit(scene)
    cface = _font(max(grid.scale.micro, 13))
    credit_lead = int(cface.size * 1.4)
    credit_lines = layouts.wrap(credit, cface, panel_w) if credit else []
    credit_lines = credit_lines[:2]
    credit_h = len(credit_lines) * credit_lead if credit_lines else 0

    reserve = credit_h + (grid.gap(1.4) if credit_lines else 0)
    head_floor = max(grid.scale.lead, 38)
    head_start = int(grid.scale.display * (1.28 if not grid.portrait else 1.45))
    head_budget = max(120, col_bottom - y - reserve - rows_h - grid.gap(2.2) - grid.gap(1.6) - 8)
    font, lines, lead = layouts.fit(scene.on_screen, grid, panel_w, head_budget, head_start,
                                    head_floor, weight="bold", max_lines=3, leading=1.20)
    y = layouts.draw_lines(draw, font, lines, panel_x, y, INK, lead)
    y += grid.gap(1.5)
    draw.rectangle([panel_x, y, panel_x + int(grid.unit * 0.085), y + max(3, int(grid.unit * 0.006))],
                   fill=ACCENT)
    y += max(3, int(grid.unit * 0.006)) + grid.gap(1.9)

    if words:
        number = _font(max(14, int(item_face.size * 0.62)), "bold")
        for position, word in enumerate(words):
            colour = ACCENT if position == 0 else MUTED
            layouts.draw_text(draw, number, panel_x, y + int(item_face.size * 0.16),
                              f"{position + 1:02d}", colour)
            layouts.draw_text(draw, item_face, panel_x + int(grid.unit * 0.062), y, word, INK)
            y += item_lead + row_gap

    if credit_lines:
        # Inside the bottom-left corner of the photo, above the subtitle row: the
        # credit belongs to the picture, and the middle of the frame is the pill's.
        cy = _pill_top(grid) - len(credit_lines) * credit_lead - grid.gap(0.8)
        if cy > photo_rect[3] * 0.62:
            for offset, line in enumerate(credit_lines):
                layouts.draw_text(draw, cface, grid.margin, cy + offset * credit_lead, line,
                                  (232, 236, 244, 214))

    # A quiet shade at the foot of the photo keeps its caption tag readable.
    foot = vertical_mask(photo_rect[2], photo_rect[3], 0.74, 1.0, 0, 150, gamma=1.4)
    shade = Image.new("RGBA", (photo_rect[2], photo_rect[3]), (*SCRIM, 0))
    shade.putalpha(foot)
    overlay.alpha_composite(shade, (photo_rect[0], photo_rect[1]))

    # The photo's own tag on the picture, so the image is named where it sits. A clip
    # that overlaps the caption row is skipped rather than drawn into the matte.
    exif_label = _clip(str(getattr(scene, "photo_label", "") or label), 30)
    tag_face = _font(max(grid.scale.micro, 15), "bold")
    tag_y = photo_rect[3] - int(tag_face.size * 1.9)
    if tag_y + tag_face.size < grid.caption_top - 2:
        layouts.draw_text(draw, tag_face, grid.margin, tag_y, exif_label, (255, 255, 255, 240))

    layer = PhotoLayer(photo, (photo_rect[2], photo_rect[3]), focus=_focus(scene),
                       **_motion(scene.photo_motion))
    return PhotoComposition(base=base, overlay=overlay, target=photo_rect, layer=layer)


def photo_plate(grid: Grid, scene, *, index: int, total: int, photo: Image.Image,
                sources: str = "") -> PhotoComposition:
    """A framed plate on paper with the headline beside it, like a magazine spread."""
    width, height = grid.width, grid.height
    base = layouts.ground(grid, dark=False, mark=False).convert("RGB")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    _masthead(draw, grid, index, total, dark=False)

    body_top = grid.body_top + int(grid.unit * 0.012)
    body_bottom = grid.body_bottom
    caption = _scene_credit(scene)
    cface = _font(max(grid.scale.micro, 13))
    caption_lead = int(cface.size * 1.4)

    if grid.portrait:
        frame_rect = (grid.margin, body_top, grid.content_width, int(height * 0.36))
        text_x = grid.margin
        text_w = grid.content_width
        text_top = frame_rect[1] + frame_rect[3] + grid.gap(2.2)
        text_bottom = body_bottom
    else:
        text_w = int(grid.content_width * 0.405)
        text_x = grid.margin
        frame_x = grid.margin + text_w + int(grid.unit * 0.060)
        frame_w = width - grid.margin - frame_x
        frame_rect = (frame_x, body_top, frame_w, int((body_bottom - body_top) * 0.86))
        text_top = body_top
        text_bottom = body_bottom

    # Photo plate with one hairline tab above it and a caption line under it.
    x, y, fw, fh = frame_rect
    draw.rectangle([x, y - grid.gap(1.0), x + int(grid.unit * 0.060), y - grid.gap(1.0) + 3], fill=ACCENT)
    label = _eyebrow_for(scene)
    label_face = _font(max(grid.scale.micro, 14), "bold")
    label_clipped = _clip(label, 34)
    layouts.draw_text(draw, label_face, x, y + fh + grid.gap(1.0), label_clipped, INK)
    if caption:
        cw = int(draw.textlength(caption, font=cface))
        layouts.draw_text(draw, cface, x + fw - cw, y + fh + grid.gap(1.05), caption, MUTED)

    ty = text_top
    kicker = _font(max(grid.scale.micro, 14), "bold")
    layouts.draw_text(draw, kicker, text_x, ty, "PLATE", ACCENT)
    ty += int(kicker.size * 1.55) + grid.gap(1.2)

    words = [word for word in (scene.keywords or []) if word][:4]
    chip_face = _font(int(grid.scale.body * 0.94))
    chip_rows_h = 0
    if words:
        chip_rows_h = int(chip_face.size * 1.9) + grid.gap(1.1)

    head_floor = max(grid.scale.lead, 36)
    head_start = int(grid.scale.display * (1.55 if not grid.portrait else 1.9))
    head_budget = max(110, text_bottom - ty - chip_rows_h - grid.gap(1.6) - 10)
    font, lines, lead = layouts.fit(scene.on_screen, grid, text_w, head_budget, head_start,
                                    head_floor, weight="bold", max_lines=4, leading=1.18)
    ty = layouts.draw_lines(draw, font, lines, text_x, ty, INK, lead)
    ty += grid.gap(1.4)
    draw.rectangle([text_x, ty, text_x + int(grid.unit * 0.085), ty + max(3, int(grid.unit * 0.006))],
                   fill=ACCENT)
    ty += max(3, int(grid.unit * 0.006)) + grid.gap(1.6)

    if words:
        cursor = text_x
        for position, word in enumerate(words):
            colour = INK if position == 0 else MUTED
            layouts.draw_text(draw, chip_face, cursor, ty, word, colour)
            cursor += int(draw.textlength(word, font=chip_face))
            if position < len(words) - 1:
                dot = " · "
                layouts.draw_text(draw, chip_face, cursor, ty, dot, ACCENT)
                cursor += int(draw.textlength(dot, font=chip_face))

    layer = PhotoLayer(photo, (fw, fh), focus=_focus(scene), **_motion(scene.photo_motion))
    return PhotoComposition(base=base, overlay=overlay, target=frame_rect, layer=layer)


def _focus(scene) -> tuple[float, float]:
    focus = getattr(scene, "photo_focus", None) or [0.5, 0.45]
    try:
        return (min(1.0, max(0.0, float(focus[0]))), min(1.0, max(0.0, float(focus[1]))))
    except (TypeError, ValueError, IndexError):
        return (0.5, 0.45)


def _motion(name: str | None) -> dict:
    """Motion presets. Pans need a slightly larger crop so the camera has room to travel."""
    motion = str(name or "zoom_in")
    if motion == "zoom_out":
        return {"zoom_from": 1.105, "zoom_to": 1.045, "drift": (0.0, 0.0)}
    if motion == "pan_left":
        return {"zoom_from": 1.12, "zoom_to": 1.12, "drift": (-0.075, 0.0)}
    if motion == "pan_right":
        return {"zoom_from": 1.12, "zoom_to": 1.12, "drift": (0.075, 0.0)}
    if motion == "pan_up":
        return {"zoom_from": 1.12, "zoom_to": 1.12, "drift": (0.0, -0.06)}
    if motion == "pan_down":
        return {"zoom_from": 1.12, "zoom_to": 1.12, "drift": (0.0, 0.06)}
    if motion == "still":
        return {"zoom_from": 1.03, "zoom_to": 1.03, "drift": (0.0, 0.0)}
    return {"zoom_from": 1.045, "zoom_to": 1.105, "drift": (0.0, 0.0)}


PHOTO_LAYOUTS = {
    "photo_full": photo_full,
    "photo_split": photo_split,
    "photo_plate": photo_plate,
}


def build(name: str, grid: Grid, scene, *, index: int, total: int, photo_path: Path,
          sources: str = "") -> PhotoComposition:
    """Loads the photo and paints every static layer of one photographic scene."""
    painter = PHOTO_LAYOUTS.get(name)
    if painter is None:
        raise KeyError(f"unknown photo layout: {name}")
    source = load_source(Path(photo_path))
    return painter(grid, scene, index=index, total=total, photo=source, sources=sources)
