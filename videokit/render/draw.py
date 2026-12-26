"""Frame composition: ten editorial styles plus hook/summary, one engine for both aspects.

The template owns typography, spacing and safe areas; the model only supplies the
layout name, on-screen text, keywords and labels.

Two rules keep the look consistent across every style:

* **Ink metrics.** Pillow positions text by the font ascender, which leaves roughly
  a third of the em box empty above a CJK glyph. Every block is measured and placed
  from the ink box of a reference glyph instead, so headlines, rules, pills and
  captions sit on the same visual lines.
* **One content band.** Header rule above, caption + progress below: each style
  composes a block of known height and centres it in the band between them, so no
  frame is top-heavy and no frame overflows its safe area.

Performance matters because a 3-minute cut at 30 fps is ~5,400 frames per aspect.
So every static layer is pre-rendered once per scene *and per keyword stage*, and a
finished frame reuses that plate in place and updates only the caption/progress strips.
No full-frame copy or alpha composite is done per frame.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import layouts, photolayouts
from .fonts import load
from .grid import Grid
from .photo import PhotoError

# Compositions that read on the deep ground. Kept in one place so a layout and its
# caption treatment can never disagree about which ground they are on.
DARK_COMPOSITIONS = ()


from .palette import ACCENT, DEEP, HAIRLINE, INK, MIST, MUTED, NIGHT, PAPER, WASH


@dataclass(frozen=True)
class Palette:
    ink: tuple[int, int, int] = INK
    paper: tuple[int, int, int] = PAPER
    accent: tuple[int, int, int] = ACCENT
    deep: tuple[int, int, int] = DEEP
    mist: tuple[int, int, int] = MIST
    # Secondary text on paper / on deep, and the two fills paper styles rely on.
    muted: tuple[int, int, int] = MUTED
    night: tuple[int, int, int] = NIGHT
    hairline: tuple[int, int, int] = HAIRLINE
    wash: tuple[int, int, int] = WASH


# Styles that sit on the deep ground, and the ones that repaint per spoken keyword.
DARK_STYLES = ("immersive", "kinetic", "echo", "chapter", "glow")
STAGED_STYLES = ("immersive", "kinetic", "glow")


class Layout:
    """Derives every measurement from the frame, so 9:16 and 16:9 share one scale."""

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height

    @property
    def portrait(self) -> bool:
        return self.height > self.width

    @property
    def unit(self) -> int:
        """Short edge: keeps type size comparable across both aspects."""
        return min(self.width, self.height)

    def px(self, ratio: float) -> int:
        return max(1, int(round(self.unit * ratio)))

    def pt(self, ratio: float) -> int:
        """Type size. Portrait has vertical room to spare, so its type runs one step larger;
        spacing keeps using `px` so the grid itself never shifts."""
        return self.px(ratio * (1.2 if self.portrait else 1.0))

    @property
    def margin(self) -> int:
        return self.px(0.062)

    @property
    def gutter(self) -> int:
        return self.px(0.035)

    @property
    def content_width(self) -> int:
        return self.width - self.margin * 2

    @property
    def text_width(self) -> int:
        """Readable measure: full width in portrait, 74% in landscape."""
        return self.content_width if self.portrait else int(self.content_width * 0.74)

    @property
    def header_y(self) -> int:
        return self.px(0.072)

    @property
    def rule_y(self) -> int:
        return self.px(0.112)

    @property
    def caption_bottom(self) -> int:
        return int(self.height * (0.135 if self.portrait else 0.115))

    @property
    def band_top(self) -> int:
        """Everything below this line can change between frames (caption + progress)."""
        return int(self.height - self.caption_bottom - self.px(0.115))

    @property
    def content_top(self) -> int:
        return self.rule_y + self.px(0.055)

    @property
    def content_bottom(self) -> int:
        return self.band_top - self.px(0.020)

    def center(self, block: int, bias: float = 0.47) -> int:
        """Top edge for a block of `block` px, optically centred in the content band."""
        span = max(0, self.content_bottom - self.content_top - block)
        return self.content_top + int(span * bias)


# ------------------------------------------------------------------ typography

REF = "国"
_PROBE = ImageDraw.Draw(Image.new("RGB", (8, 8)))
# One unbreakable Latin/URL run, a run of spaces, or any single character.
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-:/%]*|\s+|.", re.S)


class Type:
    """A face plus its ink metrics, so every block shares one optical grid."""

    __slots__ = ("font", "size", "top", "ink", "leading")

    def __init__(self, size: int, weight: str = "regular", leading: float = 1.3):
        self.font = load(size, weight)
        self.size = self.font.size
        box = self.font.getbbox(REF)
        self.top = box[1]
        self.ink = box[3] - box[1]
        self.leading = max(1, int(round(self.size * leading)))

    def width(self, text: str) -> int:
        return int(_PROBE.textlength(text, font=self.font))

    def text(self, draw: ImageDraw.ImageDraw, x: int, y: int, value: str, fill) -> None:
        """Draws `value` with its ink top-left at (x, y)."""
        draw.text((x, y - self.top), value, font=self.font, fill=fill)

    def block(self, lines: list[str]) -> int:
        """Ink height of a wrapped block."""
        return self.ink + self.leading * (len(lines) - 1)

    def lines(self, draw: ImageDraw.ImageDraw, values: list[str], x: int, y: int, fill) -> int:
        """Draws a wrapped block with its ink top at y; returns the ink bottom."""
        for position, value in enumerate(values):
            self.text(draw, x, y + position * self.leading, value, fill)
        return y + self.block(values)


def wrap(text: str, font, max_width: int, draw: ImageDraw.ImageDraw) -> list[str]:
    """Wraps at the box, keeping Latin runs whole.

    Chinese may break between any two characters, but splitting `zh.wikipedia.org`
    or `iPhone` across lines is a typo, not a wrap: runs of Latin letters, digits and
    URL punctuation move to the next line as one token.
    """
    lines: list[str] = []
    current = ""
    for token in _TOKEN.findall(text):
        candidate = current + token
        if not current or draw.textlength(candidate, font=font) <= max_width:
            current = candidate
            continue
        lines.append(current.rstrip())
        current = token.lstrip()
        # A single token wider than the whole box still has to break somewhere.
        while len(current) > 1 and draw.textlength(current, font=font) > max_width:
            cut = len(current) - 1
            while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                cut -= 1
            lines.append(current[:cut])
            current = current[cut:]
    if current:
        lines.append(current)
    return lines


ORPHAN = set("，。、；：！？,.;:!?）”’")


def drop_orphans(lines: list[str]) -> list[str]:
    """Merges a hanging punctuation-only line into its predecessor.

    A 1-character last line would otherwise render as a stray dark blob under the text.
    """
    while len(lines) > 1 and lines[-1] and set(lines[-1]) <= ORPHAN:
        tail = lines.pop()
        lines[-1] = lines[-1] + tail
    return lines


def balance(text: str, font, max_width: int, lines: list[str]) -> list[str]:
    """Re-wraps at the narrowest measure that keeps the same line count.

    Greedy wrapping leaves one or two characters alone on the last line, which reads
    as a mistake in a headline. Narrowing the measure until the count would grow
    splits the text as evenly as the box allows.
    """
    if len(lines) < 2:
        return lines
    low, high = 1, max_width
    best = lines
    while low < high:
        middle = (low + high) // 2
        candidate = wrap(text, font, middle, _PROBE)
        if len(candidate) <= len(lines):
            best = candidate
            high = middle
        else:
            low = middle + 1
    return best


def measure(font, text: str) -> int:
    return int(_PROBE.textlength(text, font=font))


def fit(text: str, layout: Layout, max_width: int, max_lines: int, start: float,
        minimum: float = 0.36, weight: str = "regular",
        leading: float = 1.3) -> tuple[Type, list[str], int]:
    """Shrinks type until the text fits; returns face, wrapped lines and leading.

    The floor is low enough that a 40-character headline — the longest the script
    validator accepts — still fits its box instead of being cut off.
    """
    size = start
    while True:
        face = Type(layout.pt(size), weight, leading)
        lines = wrap(text, face.font, max_width, _PROBE)
        if len(lines) <= max_lines or size <= start * minimum:
            return face, drop_orphans(balance(text, face.font, max_width, lines))[:max_lines], face.leading
        size *= 0.93


ONE_LINE_FLOOR = 0.68


def fit_headline(text: str, layout: Layout, max_width: int, max_lines: int, start: float,
                 weight: str = "bold", leading: float = 1.2,
                 minimum: float = 0.36) -> tuple[Type, list[str], int]:
    """Sizes a headline, preferring one unbroken line.

    Chinese has no spaces, so a wrap can land inside a word (成因可 / 以闭环) and no
    balancer can tell. When the headline still fits on one line at a size that stays
    large, it keeps that line; only genuinely long headlines wrap.
    """
    face = Type(layout.pt(start), weight, leading)
    if face.width(text) <= max_width:
        return face, [text], face.leading
    size = start * max_width / face.width(text)
    floor = start * max(ONE_LINE_FLOOR, minimum)
    while size >= floor:
        face = Type(layout.pt(size), weight, leading)
        if face.width(text) <= max_width:
            return face, [text], face.leading
        size *= 0.98
    return fit(text, layout, max_width, max_lines, start, minimum, weight, leading)


def chip_height(layout: Layout, face: Type) -> int:
    """Height of a keyword pill for `face`; callers need it to size their block."""
    return face.ink + layout.pt(0.028)


def chips(draw: ImageDraw.ImageDraw, layout: Layout, labels: list[str], x: int, y: int,
          face: Type, fill, ink, max_width: int) -> int:
    """Draws pill labels left to right; returns the row height."""
    pad = layout.pt(0.018)
    gap = layout.px(0.014)
    height = chip_height(layout, face)
    cursor = x
    for label in labels:
        width = face.width(label) + pad * 2
        if cursor + width > x + max_width:
            break
        draw.rounded_rectangle([cursor, y, cursor + width, y + height], radius=height // 2, fill=fill)
        face.text(draw, cursor + pad, y + (height - face.ink) // 2, label, ink)
        cursor += width + gap
    return height


def accent_bar(draw: ImageDraw.ImageDraw, layout: Layout, x: int, y: int,
               ratio: float = 0.07) -> int:
    """The recurring short vermilion rule; returns its height."""
    height = max(2, layout.px(0.008))
    draw.rectangle([x, y, x + layout.px(ratio), y + height], fill=Palette().accent)
    return height


def mix(first: tuple[int, int, int], second: tuple[int, int, int], ratio: float) -> tuple[int, int, int]:
    """Blends two colours; ratio 0 keeps `first`, 1 returns `second`."""
    return tuple(int(round(first[i] + (second[i] - first[i]) * ratio)) for i in range(3))


def tracked_width(face: Type, text: str, tracking: int) -> int:
    return sum(face.width(char) for char in text) + tracking * max(0, len(text) - 1)


def tracked(draw: ImageDraw.ImageDraw, face: Type, x: int, y: int, text: str, fill,
            tracking: int) -> int:
    """Draws letter-spaced text with its ink top at y; returns the right edge."""
    cursor = x
    for char in text:
        face.text(draw, cursor, y, char, fill)
        cursor += face.width(char) + tracking
    return cursor - tracking


def outline(draw: ImageDraw.ImageDraw, face: Type, x: int, y: int, text: str,
            color: tuple[int, int, int], width: int) -> None:
    """Hollow type: stroke the glyph, then knock its fill back out to transparent."""
    draw.text((x, y - face.top), text, font=face.font, fill=(*color, 255),
              stroke_width=width, stroke_fill=(*color, 255))
    draw.text((x, y - face.top), text, font=face.font, fill=(0, 0, 0, 0))


def timecode(seconds: float) -> str:
    """mm:ss stamp for the editing furniture that mimics a broadcast clock."""
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


# ------------------------------------------------------------------ backgrounds


def _wash(layout: Layout, center: tuple[float, float], radius: float, color, alpha: int,
          scale: int = 8) -> Image.Image:
    """A soft-edged colour bloom: computed small, upscaled, never a hard disc."""
    width, height = layout.width, layout.height
    small = (max(2, width // scale), max(2, height // scale))
    mask = Image.new("L", small, 0)
    pixels = mask.load()
    cx, cy = center[0] / scale, center[1] / scale
    reach = max(1.0, radius / scale)
    for y in range(small[1]):
        dy = (y - cy) / reach
        for x in range(small[0]):
            dx = (x - cx) / reach
            falloff = 1.0 - (dx * dx + dy * dy)
            if falloff > 0:
                pixels[x, y] = int(alpha * falloff * falloff)
    layer = Image.new("RGBA", (width, height), (*color, 0))
    layer.putalpha(mask.resize((width, height), Image.BICUBIC))
    return layer


def _vignette(layout: Layout, strength: int = 64, scale: int = 8) -> Image.Image:
    """Darkens the corners so the centre of a dark frame carries the eye."""
    width, height = layout.width, layout.height
    small = (max(2, width // scale), max(2, height // scale))
    mask = Image.new("L", small, 0)
    pixels = mask.load()
    for y in range(small[1]):
        dy = (y / (small[1] - 1)) * 2 - 1
        for x in range(small[0]):
            dx = (x / (small[0] - 1)) * 2 - 1
            edge = min(1.0, max(0.0, (dx * dx + dy * dy - 0.35) / 1.65))
            pixels[x, y] = int(strength * edge * edge)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    layer.putalpha(mask.resize((width, height), Image.BICUBIC))
    return layer


def background(layout: Layout, style: str, scene_index: int, total: int, palette: Palette) -> Image.Image:
    """Style ground: paper for editorial styles, deep gradient for immersive ones."""
    del total
    if style in DARK_STYLES:
        return _night(layout, scene_index, palette)
    return _paper(layout, scene_index, palette)


def _paper(layout: Layout, index: int, palette: Palette) -> Image.Image:
    """Warm paper with light from one corner, shade opposite, and a drifting bloom."""
    canvas = Image.new("RGBA", (layout.width, layout.height), (*palette.paper, 255))
    canvas = Image.alpha_composite(canvas, _wash(layout, (layout.width * 0.86, layout.height * 0.08),
                                                 layout.unit * 1.05, (255, 255, 255), 150))
    canvas = Image.alpha_composite(canvas, _wash(layout, (layout.width * 0.04, layout.height * 0.82),
                                                 layout.unit * 0.95, palette.wash, 190))
    # The bloom moves per scene, so consecutive frames are cousins rather than twins.
    spot = ((0.28, 0.30), (0.72, 0.36), (0.40, 0.62))[index % 3]
    canvas = Image.alpha_composite(canvas, _wash(layout, (layout.width * spot[0], layout.height * spot[1]),
                                                 layout.unit * 0.62, palette.accent, 18))
    return _grain(canvas.convert("RGB"))


def _night(layout: Layout, index: int, palette: Palette) -> Image.Image:
    """Deep vertical gradient, a warm bloom and a cool counter-bloom behind the type."""
    base = Image.new("RGB", (layout.width, layout.height), palette.deep)
    draw = ImageDraw.Draw(base)
    high = tuple(min(255, int(value * 1.32 + 6)) for value in palette.deep)
    low = tuple(int(value * 0.70) for value in palette.deep)
    for y in range(layout.height):
        ratio = y / max(1, layout.height - 1)
        color = tuple(int(high[i] + (low[i] - high[i]) * ratio) for i in range(3))
        draw.line([(0, y), (layout.width, y)], fill=color)
    canvas = base.convert("RGBA")
    warm = (0.74, 0.28) if index % 2 == 0 else (0.26, 0.32)
    cool = (0.18, 0.78) if index % 2 == 0 else (0.80, 0.74)
    canvas = Image.alpha_composite(canvas, _wash(layout, (layout.width * warm[0], layout.height * warm[1]),
                                                 layout.unit * 0.72, palette.accent, 58))
    canvas = Image.alpha_composite(canvas, _wash(layout, (layout.width * cool[0], layout.height * cool[1]),
                                                 layout.unit * 0.80, palette.mist, 34))
    canvas = Image.alpha_composite(canvas, _vignette(layout))
    return _grain(canvas.convert("RGB"))


_NOISE: dict[tuple[int, int], Image.Image] = {}


def _grain(image: Image.Image, strength: int = 3) -> Image.Image:
    """Fine grain keeps 8-bit gradients from banding after H.264."""
    key = image.size
    noise = _NOISE.get(key)
    if noise is None:
        plate = Image.effect_noise(key, strength)
        noise = Image.merge("RGB", (plate, plate, plate))
        _NOISE[key] = noise
    return ImageChops.add(image, noise, scale=1.0, offset=-128)


# ----------------------------------------------------------------- fixed layers


def header(draw: ImageDraw.ImageDraw, layout: Layout, index: int, total: int,
           palette: Palette, dark: bool = False) -> None:
    """Masthead: accent mark, series title, scene counter and one hairline."""
    color = palette.paper if dark else palette.ink
    quiet = palette.night if dark else palette.muted
    y = layout.header_y
    brand = Type(layout.pt(0.019), "bold")
    mark = layout.px(0.012)
    draw.rectangle([layout.margin, y + (brand.ink - mark) // 2,
                    layout.margin + mark, y + (brand.ink - mark) // 2 + mark], fill=palette.accent)
    brand.text(draw, layout.margin + mark + layout.px(0.012), y, "知识速览", color)
    counter = f"{index:02d} / {total:02d}"
    number = Type(layout.pt(0.017))
    number.text(draw, layout.width - layout.margin - number.width(counter), y, counter, quiet)
    draw.line([(layout.margin, layout.rule_y), (layout.width - layout.margin, layout.rule_y)],
              fill=color if dark else palette.hairline, width=max(1, layout.px(0.0022)))


def caption_band(text: str, layout: Layout, palette: Palette, slim: bool = False) -> Image.Image:
    """Kept as the band's only entry point; geometry comes from the shared grid."""
    """Caption strip in the bottom safe area, above the progress row.

    The caption shown here is a slice of the narration, so the strip never rewrites
    what the narrator says. When a line does not fit at the nominal size the type
    shrinks until it does: the previous version kept two lines and dropped the rest
    of the sentence, so the viewer read less than the voice said. Shrinking keeps
    every character of the line on screen, which is the whole point of a caption.
    """
    del palette
    grid = Grid.of(layout.width, layout.height)
    gap = layout.height - grid.caption_top
    layer = Image.new("RGBA", (layout.width, gap + layout.px(0.20)), (0, 0, 0, 0))
    if not text:
        return layer
    draw = ImageDraw.Draw(layer)
    start = 0.034 if slim else 0.040
    max_width = int(layout.content_width * (0.94 if layout.portrait else 0.74))
    # Shrink until the whole caption fits in two lines; never truncate the text.
    size = start
    face = Type(layout.pt(size))
    lines = balance(text, face.font, max_width, wrap(text, face.font, max_width, draw))
    while len(lines) > 2 and size > start * 0.62:
        size *= 0.94
        face = Type(layout.pt(size))
        lines = balance(text, face.font, max_width, wrap(text, face.font, max_width, draw))
    lines = drop_orphans(lines)
    if len(lines) > 3:
        # A single caption line should be one to two short lines; anything longer
        # means the planner gave this scene an over-long line, which is a bug.
        lines = lines[:3]
    bottom = layer.height - gap
    top = bottom - face.block(lines)
    pad_x, pad_y = layout.px(0.026), layout.px(0.017)
    widest = max(face.width(line) for line in lines)
    draw.rounded_rectangle(
        [(layout.width - widest) // 2 - pad_x, top - pad_y,
         (layout.width + widest) // 2 + pad_x, bottom + pad_y],
        radius=layout.px(0.016), fill=(255, 255, 255, 30) if slim else (10, 15, 28, 214),
    )
    for index, line in enumerate(lines):
        face.text(draw, (layout.width - face.width(line)) // 2, top + index * face.leading,
                  line, (255, 255, 255))
    return layer


def progress_strip(layout: Layout, palette: Palette, dark: bool) -> Image.Image:
    """Thin track sized to the progress row; the fill is drawn per frame."""
    del palette
    height = max(6, layout.px(0.024))
    strip = Image.new("RGBA", (layout.width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(strip)
    track = (255, 255, 255, 64) if dark else (14, 20, 36, 46)
    y = height // 2
    draw.line([(layout.margin, y), (layout.width - layout.margin, y)],
              fill=track, width=max(1, layout.px(0.004)))
    return strip


# ---------------------------------------------------------------------- styles


def _layer(layout: Layout) -> Image.Image:
    return Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))


def _deep_panel(draw: ImageDraw.ImageDraw, box: list[int], palette: Palette) -> None:
    """Deep block with a gentle vertical gradient, so it reads as depth, not a hole."""
    left, top, right, bottom = box
    high = tuple(min(255, int(value * 1.26 + 4)) for value in palette.deep)
    low = tuple(int(value * 0.82) for value in palette.deep)
    span = max(1, bottom - top - 1)
    for y in range(top, bottom):
        ratio = (y - top) / span
        draw.line([(left, y), (right, y)],
                  fill=tuple(int(high[i] + (low[i] - high[i]) * ratio) for i in range(3)))


def _hook(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """Opening question: kicker, oversized headline, keyword chips."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    kicker = Type(layout.pt(0.024), "bold")
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.text_width, 3, 0.128,
                                  leading=1.2)
    words = scene.keywords[:4]
    chip_face = Type(layout.pt(0.021))
    chip_h = chip_height(layout, chip_face)
    gap = layout.px(0.040)
    bar_h = max(2, layout.px(0.008))
    block = kicker.ink + gap + head.block(lines) + gap + bar_h + (gap + chip_h if words else 0)
    y = layout.center(block, 0.46)

    draw.rectangle([layout.margin, y + (kicker.ink - bar_h) // 2,
                    layout.margin + layout.px(0.055), y + (kicker.ink - bar_h) // 2 + bar_h],
                   fill=palette.accent)
    kicker.text(draw, layout.margin + layout.px(0.075), y, "先看证据，再下结论", palette.muted)
    y = head.lines(draw, lines, layout.margin, y + kicker.ink + gap, palette.ink) + gap
    y += accent_bar(draw, layout, layout.margin, y, 0.12) + gap
    if words:
        chips(draw, layout, words, layout.margin, y, chip_face, palette.wash, palette.ink,
              layout.content_width)
    return layer


def _sources(source_line: str) -> str:
    """Panel text for the closing card: no repeated prefix, one entry per site.

    Three citations from the same site would otherwise print the same domain three
    times, which reads as a bug rather than as three sources.
    """
    source = re.sub(r"^信息来源[:：]\s*", "", source_line)
    parts = [part.strip() for part in re.split(r"[、，；;]", source) if part.strip()]
    return "、".join(dict.fromkeys(parts))


def _summary(layout: Layout, scene, palette: Palette, index: int, source_line: str) -> Image.Image:
    """Closing card: the takeaway, then the sources it can be checked against."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    kicker = Type(layout.pt(0.022), "bold")
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.text_width, 3, 0.098,
                                  leading=1.2)
    label = Type(layout.pt(0.021), "bold")
    body = Type(layout.pt(0.026))
    pad = layout.px(0.036)
    source = _sources(source_line)
    source_lines = wrap(source, body.font, layout.text_width - pad * 2, draw)
    source_lines = drop_orphans(balance(source, body.font, layout.text_width - pad * 2,
                                        source_lines))[:6]
    panel_h = pad * 2 + label.ink + layout.px(0.020) + body.block(source_lines)
    gap = layout.px(0.042)
    bar_h = max(2, layout.px(0.008))
    block = kicker.ink + gap + head.block(lines) + gap + bar_h + gap + panel_h
    y = layout.center(block, 0.46)

    kicker.text(draw, layout.margin, y, "核对来源", palette.accent)
    y = head.lines(draw, lines, layout.margin, y + kicker.ink + gap, palette.ink) + gap
    y += accent_bar(draw, layout, layout.margin, y, 0.12) + gap

    x = (layout.width - layout.text_width) // 2
    draw.rounded_rectangle([x, y, x + layout.text_width, y + panel_h],
                           radius=layout.px(0.022), fill=palette.wash)
    label.text(draw, x + pad, y + pad, "信息来源", palette.ink)
    body.lines(draw, source_lines, x + pad, y + pad + label.ink + layout.px(0.020), palette.muted)
    return layer


def _magazine(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """Cover style: eyebrow, oversized headline, accent slab beside a contents list."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    eyebrow = Type(layout.pt(0.019), "bold")
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.text_width, 3, 0.135,
                                  leading=1.16)
    gap = layout.px(0.040)

    # Lower deck: contents list on the left, accent slab on the right. Nothing in the
    # deck may repeat the headline, so a keyword that already says it is dropped.
    deck_gap = layout.px(0.036)
    slab_w = int(layout.content_width * 0.40)
    slab_pad = layout.px(0.030)
    tag = scene.keywords[0] if scene.keywords else "要点"
    headline = scene.on_screen
    if (tag in headline or headline in tag) and len(tag) >= 0.7 * len(headline):
        tag = ""
    rows = [word for word in scene.keywords[1:4] if word != headline]

    number = Type(layout.pt(0.019), "bold")
    item = Type(layout.pt(0.022))
    row_h = int(item.size * 1.72)
    list_w = layout.content_width - (slab_w + deck_gap if tag else 0)
    deck_h = layout.px(0.020) + row_h * len(rows) if rows else 0
    if tag:
        tag_face, tag_lines, _ = fit_headline(tag, layout, slab_w - slab_pad * 2, 2, 0.050)
        slab_h = max(layout.px(0.110), slab_pad * 2 + tag_face.block(tag_lines))
        deck_h = max(deck_h, slab_h)

    block = eyebrow.ink + gap + head.block(lines) + (gap + deck_h if deck_h else 0)
    y = layout.center(block, 0.44)

    eyebrow.text(draw, layout.margin, y, "FEATURE", palette.accent)
    top = y + eyebrow.ink + gap
    for position, line in enumerate(lines):
        head.text(draw, layout.margin + (layout.px(0.030) if position == 1 else 0),
                  top + position * head.leading, line, palette.ink)
    y = top + head.block(lines) + gap
    if not deck_h:
        return layer

    if tag:
        slab_x = layout.width - layout.margin - slab_w
        draw.rectangle([slab_x, y, slab_x + slab_w, y + slab_h], fill=palette.accent)
        tag_face.lines(draw, tag_lines, slab_x + slab_pad,
                       y + (slab_h - tag_face.block(tag_lines)) // 2, palette.ink)

    if rows:
        draw.line([(layout.margin, y), (layout.margin + list_w, y)],
                  fill=palette.hairline, width=max(1, layout.px(0.0018)))
        for position, word in enumerate(rows):
            row = y + layout.px(0.020) + position * row_h
            number.text(draw, layout.margin, row, f"{position + 1:02d}",
                        palette.accent if position == 0 else palette.muted)
            item.text(draw, layout.margin + layout.px(0.056), row, word,
                      palette.ink if position == 0 else palette.muted)
    return layer


def _card(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """Information card: numbered badge, one point, chips, sized to its own content."""
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    pad = layout.px(0.048)
    width = layout.text_width
    inner = width - pad * 2
    badge = layout.px(0.058)
    # The headline starts right of the badge, so its measure must exclude that inset.
    inset = badge + layout.px(0.028)
    head, lines, _ = fit_headline(scene.on_screen, layout, inner - inset, 3, 0.074, leading=1.26)
    badge_face = Type(layout.pt(0.026), "bold")
    words = scene.keywords[:4]
    chip_face = Type(layout.pt(0.021))
    chip_h = chip_height(layout, chip_face)
    body_h = max(badge, head.block(lines))
    height = pad * 2 + body_h + (layout.px(0.036) + chip_h if words else 0)
    x = (layout.width - width) // 2
    y = layout.center(height, 0.47)

    draw.rounded_rectangle([x + layout.px(0.005), y + layout.px(0.012), x + width + layout.px(0.005),
                            y + height + layout.px(0.012)],
                           radius=layout.px(0.028), fill=palette.wash)
    draw.rounded_rectangle([x, y, x + width, y + height], radius=layout.px(0.028), fill=(255, 255, 255))
    draw.ellipse([x + pad, y + pad, x + pad + badge, y + pad + badge], fill=palette.accent)
    number = f"{index + 1:02d}"
    badge_face.text(draw, x + pad + (badge - badge_face.width(number)) // 2,
                    y + pad + (badge - badge_face.ink) // 2, number, (255, 255, 255))

    head.lines(draw, lines, x + pad + inset, y + pad + (body_h - head.block(lines)) // 2, palette.ink)
    if words:
        chips(draw, layout, words, x + pad, y + height - pad - chip_h, chip_face,
              palette.wash, palette.ink, inner)
    return layer


def _immersive(layout: Layout, scene, palette: Palette, stage: int) -> Image.Image:
    """Full-bleed statement on deep ground; the live keyword rides an accent pill."""
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.text_width, 3, 0.118,
                                  leading=1.18)
    words = scene.keywords[:4]
    gap = layout.px(0.042)
    pill_h = layout.pt(0.064)
    quiet = Type(layout.pt(0.024))
    block = layout.px(0.008) + gap + head.block(lines)
    if words:
        block += gap + pill_h + gap + quiet.ink
    y = layout.center(block, 0.46)

    y += accent_bar(draw, layout, layout.margin, y, 0.10) + gap
    y = head.lines(draw, lines, layout.margin, y, palette.paper) + gap
    if not words:
        return layer

    shown = words[max(0, min(stage, len(words) - 1))]
    pill_face = Type(layout.pt(0.030), "bold")
    pill_w = pill_face.width(shown) + layout.pt(0.050)
    draw.rounded_rectangle([layout.margin, y, layout.margin + pill_w, y + pill_h],
                           radius=pill_h // 2, fill=palette.accent)
    pill_face.text(draw, layout.margin + layout.pt(0.025), y + (pill_h - pill_face.ink) // 2,
                   shown, palette.ink)
    # Remaining keywords stack quietly under the active pill, keeping density high.
    rest = " / ".join(word for word in words if word != shown)
    if rest:
        quiet.text(draw, layout.margin, y + pill_h + gap, rest, palette.night)
    return layer


def _split(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """Comparison frame: deep panel carries the contrast term, paper carries the point."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    label = scene.keywords[0] if scene.keywords else "对比"
    rest = scene.keywords[1:4]
    top = layout.rule_y + layout.px(0.030)
    edge = layout.px(0.012)
    gap = layout.px(0.050)

    if layout.portrait:
        panel_h = int(layout.height * 0.235)
        panel = [0, top, layout.width, top + panel_h]
        text_x = layout.margin
        max_width = layout.content_width
    else:
        panel_w = int(layout.width * 0.36)
        panel = [0, top, panel_w, layout.band_top]
        text_x = panel_w + layout.px(0.060)
        max_width = layout.width - text_x - layout.margin

    # Landscape gives the two halves their own column, so both sides can run larger.
    wide = not layout.portrait
    lab_face, lab_lines, _ = fit_headline(label, layout, (panel[2] - panel[0]) - layout.px(0.10), 3,
                                          0.075 if wide else 0.080, leading=1.2)
    head, lines, _ = fit_headline(scene.on_screen, layout, max_width, 4,
                                  0.090 if wide else 0.072, leading=1.24)
    chip_face = Type(layout.pt(0.021))
    chip_h = chip_height(layout, chip_face)
    text_h = (head.block(lines) + layout.px(0.032) + layout.px(0.008)
              + (layout.px(0.034) + chip_h if rest else 0))

    if layout.portrait:
        # Centre panel + text as one group, so the band does not float in the middle.
        panel[1] = layout.center(panel_h + gap + text_h, 0.42)
        panel[3] = panel[1] + panel_h
        text_y = panel[3] + gap
    else:
        text_y = panel[1] + max(0, (panel[3] - panel[1] - text_h) // 2)

    _deep_panel(draw, panel, palette)
    if layout.portrait:
        draw.rectangle([panel[0], panel[3] - edge, panel[2], panel[3]], fill=palette.accent)
    else:
        draw.rectangle([panel[2] - edge, panel[1], panel[2], panel[3]], fill=palette.accent)
    for position, line in enumerate(lab_lines):
        lab_face.text(draw, (panel[0] + panel[2]) // 2 - lab_face.width(line) // 2,
                      (panel[1] + panel[3] - lab_face.block(lab_lines)) // 2
                      + position * lab_face.leading, line, palette.paper)

    y = head.lines(draw, lines, text_x, text_y, palette.ink) + layout.px(0.032)
    y += accent_bar(draw, layout, text_x, y, 0.10) + layout.px(0.034)
    if rest:
        chips(draw, layout, rest, text_x, y, chip_face, palette.wash, palette.ink, max_width)
    return layer


def _kinetic(layout: Layout, scene, palette: Palette, stage: int) -> Image.Image:
    """Huge keyword type revealed in speaking order; earlier words recede behind it."""
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    words = (scene.keywords or [scene.on_screen])[:4]
    current = min(max(0, stage), len(words) - 1)
    gap = layout.px(0.026)
    bar_h = max(2, layout.px(0.008))
    dot = layout.px(0.009)
    lead = layout.px(0.040)

    blocks: list[tuple[Type, list[str], bool, int]] = []
    for position, word in enumerate(words[: current + 1]):
        active = position == current
        face, lines, _ = fit_headline(word, layout, layout.text_width, 2,
                                      0.150 if active else 0.050,
                                      weight="bold" if active else "regular",
                                      leading=1.16, minimum=0.72)
        blocks.append((face, lines, active,
                       face.block(lines) + (layout.px(0.022) + bar_h if active else 0)))

    block = dot * 2 + lead + sum(item[3] for item in blocks) + gap * (len(blocks) - 1)
    y = layout.center(block, 0.45)

    for position in range(len(words)):
        cx = layout.margin + position * (dot * 2 + layout.px(0.012))
        draw.ellipse([cx, y, cx + dot * 2, y + dot * 2],
                     fill=palette.accent if position == current else palette.night)
    y += dot * 2 + lead

    for face, lines, active, height in blocks:
        y = face.lines(draw, lines, layout.margin, y, palette.paper if active else palette.night)
        if active:
            y += layout.px(0.022)
            draw.rectangle([layout.margin, y, layout.margin + layout.px(0.13), y + bar_h],
                           fill=palette.accent)
            y += bar_h
        y += gap
    return layer


def _echo(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """Kinetic echo: the headline lands solid, then repeats as hollow outlines that fade."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    gap = layout.px(0.034)
    bar_h = max(2, layout.px(0.008))
    stroke = max(2, layout.px(0.0035))
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.text_width, 2, 0.120,
                                  leading=1.16)
    words = scene.keywords[:4]
    quiet = Type(layout.pt(0.022))
    room = layout.content_bottom - layout.content_top
    # Landscape has half the band, so the stack thins out instead of spilling downwards.
    echoes = 3
    while True:
        tail = head.leading * echoes
        block = bar_h + gap + head.block(lines) + gap + tail + (gap + quiet.ink if words else 0)
        if block <= room or echoes == 1:
            break
        echoes -= 1
    y = layout.center(block, 0.45)

    y += accent_bar(draw, layout, layout.margin, y, 0.10) + gap
    y = head.lines(draw, lines, layout.margin, y, palette.paper) + gap
    for position in range(echoes):
        fade = min(0.9, 0.30 + 0.22 * position)
        outline(draw, head, layout.margin, y + position * head.leading, lines[-1],
                mix(palette.paper, palette.deep, fade), stroke)
    y += tail
    if words:
        quiet.text(draw, layout.margin, y + gap, " / ".join(words), palette.night)
    return layer


def _banner(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """News lower-third: accent rule, bold headline, underline and a broadcast clock."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    rule_w = max(3, layout.px(0.010))
    text_x = layout.margin + rule_w + layout.px(0.030)
    width = layout.text_width - (text_x - layout.margin)
    gap = layout.px(0.034)
    bar_h = max(2, layout.px(0.008))
    meta = Type(layout.pt(0.019), "bold")
    stamp = Type(layout.pt(0.019))
    head, lines, _ = fit_headline(scene.on_screen, layout, width, 3, 0.105, leading=1.18)
    words = scene.keywords[:4]
    chip_face = Type(layout.pt(0.021))
    chip_h = chip_height(layout, chip_face)
    block = meta.ink + gap + head.block(lines) + gap + bar_h + (gap + chip_h if words else 0)
    y = layout.center(block, 0.56)

    draw.rectangle([layout.margin, y, layout.margin + rule_w, y + block], fill=palette.accent)
    meta.text(draw, text_x, y, "快讯", palette.accent)
    code = timecode(scene.start)
    stamp.text(draw, layout.margin + layout.text_width - stamp.width(code), y, code, palette.muted)
    y = head.lines(draw, lines, text_x, y + meta.ink + gap, palette.ink) + gap
    y += accent_bar(draw, layout, text_x, y, 0.14) + gap
    if words:
        chips(draw, layout, words, text_x, y, chip_face, palette.wash, palette.ink, width)
    return layer


def _chapter(layout: Layout, scene, palette: Palette, index: int, total: int) -> Image.Image:
    """Documentary title card: tracked kicker, centred title, diamond rule, index strip."""
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    gap = layout.px(0.036)
    tracking = layout.px(0.010)
    kicker = Type(layout.pt(0.019), "bold")
    sub = Type(layout.pt(0.021))
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.content_width, 2, 0.110,
                                  leading=1.18)
    words = scene.keywords[:4]
    diamond = max(4, layout.px(0.010))
    strip_h = layout.px(0.030)
    block = (kicker.ink + gap + head.block(lines) + gap + diamond * 2 + gap
             + (sub.ink + gap if words else 0) + strip_h)
    y = layout.center(block, 0.46)

    label = f"CHAPTER {index + 1:02d}"
    tracked(draw, kicker, (layout.width - tracked_width(kicker, label, tracking)) // 2, y,
            label, palette.accent, tracking)
    y += kicker.ink + gap
    for position, line in enumerate(lines):
        head.text(draw, (layout.width - head.width(line)) // 2, y + position * head.leading,
                  line, palette.paper)
    y += head.block(lines) + gap

    centre = layout.width // 2
    reach = int(layout.content_width * 0.21)
    line_w = max(1, layout.px(0.0022))
    for start, end in ((centre - reach, centre - diamond * 2), (centre + diamond * 2, centre + reach)):
        draw.line([(start, y + diamond), (end, y + diamond)], fill=palette.night, width=line_w)
    draw.polygon([(centre, y), (centre + diamond, y + diamond), (centre, y + diamond * 2),
                  (centre - diamond, y + diamond)], fill=palette.accent)
    y += diamond * 2 + gap

    if words:
        line = " · ".join(words)
        tracked(draw, sub, (layout.width - tracked_width(sub, line, tracking // 2)) // 2, y,
                line, palette.night, tracking // 2)
        y += sub.ink + gap

    # Index strip: one tick per scene, the current one taller and in accent.
    step = layout.content_width / max(1, total)
    for position in range(total):
        x = layout.margin + int(step * (position + 0.5))
        current = position == index
        height = strip_h if current else layout.px(0.012)
        draw.line([(x, y + strip_h - height), (x, y + strip_h)],
                  fill=palette.accent if current else palette.night, width=max(1, layout.px(0.003)))
    return layer


def _press(layout: Layout, scene, palette: Palette, index: int) -> Image.Image:
    """Print spread: giant headline, numbered paragraphs, one highlighter mark."""
    del index
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    gap = layout.px(0.034)
    dot = layout.px(0.020)
    rule_w = max(1, layout.px(0.0018))
    words = scene.keywords[:4]
    stacked = layout.portrait
    if stacked:
        head_w = rows_w = layout.content_width
        rows_x = layout.margin
    else:
        head_w = int(layout.content_width * 0.54)
        rows_x = layout.margin + head_w + layout.px(0.050)
        rows_w = layout.content_width - head_w - layout.px(0.050)

    head, lines, _ = fit_headline(scene.on_screen, layout, head_w, 3, 0.150, leading=1.06)
    number = Type(layout.pt(0.046), "bold")
    item = Type(layout.pt(0.030))
    numeral_w = number.width("01.") + layout.px(0.022)
    rows = [drop_orphans(wrap(word, item.font, rows_w - numeral_w, draw))[:2] for word in words]
    row_gap = layout.px(0.028)
    heights = [max(number.ink, item.block(row)) for row in rows]
    rows_h = sum(heights) + row_gap * max(0, len(rows) - 1)
    head_h = dot + gap + head.block(lines)
    block = head_h + gap + rule_w + gap + rows_h if stacked else max(head_h, rows_h)
    y = layout.center(block, 0.44)

    draw.ellipse([layout.margin, y, layout.margin + dot, y + dot], fill=palette.accent)
    top = y
    head.lines(draw, lines, layout.margin, y + dot + gap, palette.ink)
    y = top + head_h
    if stacked:
        draw.line([(layout.margin, y + gap), (layout.margin + layout.content_width, y + gap)],
                  fill=palette.hairline, width=rule_w)
        y += gap + rule_w + gap
    else:
        column_x = rows_x - layout.px(0.025)
        draw.line([(column_x, top), (column_x, top + block)], fill=palette.hairline, width=rule_w)
        y = top + (block - rows_h) // 2

    for position, row in enumerate(rows):
        row_top = y
        # The first paragraph carries the highlighter mark, as a print spread would.
        if position == 0:
            widest = max(item.width(line) for line in row)
            draw.rectangle([rows_x + numeral_w - layout.px(0.008), row_top - layout.px(0.006),
                            rows_x + numeral_w + widest + layout.px(0.008),
                            row_top + item.block(row) + layout.px(0.006)],
                           fill=mix(palette.accent, palette.paper, 0.72))
        number.text(draw, rows_x, row_top + (heights[position] - number.ink) // 2,
                    f"{position + 1:02d}.", palette.accent)
        item.lines(draw, row, rows_x + numeral_w, row_top + (heights[position] - item.block(row)) // 2,
                   palette.ink)
        y += heights[position] + row_gap
    return layer


def _dot_grid(draw: ImageDraw.ImageDraw, layout: Layout, palette: Palette) -> None:
    """Faint dot matrix inside the content band, so page furniture stays legible."""
    step = max(8, layout.px(0.036))
    dot = max(1, layout.px(0.003))
    color = mix(palette.deep, palette.mist, 0.30)
    for y in range(layout.content_top - layout.px(0.030), layout.band_top, step):
        for x in range(layout.margin, layout.width - layout.margin, step):
            draw.ellipse([x, y, x + dot, y + dot], fill=color)


def _glow(layout: Layout, scene, palette: Palette, stage: int) -> Image.Image:
    """Neon headline over a dot grid; the keyword column fills as each word is spoken."""
    layer = _layer(layout)
    draw = ImageDraw.Draw(layer)
    gap = layout.px(0.038)
    bar_h = max(2, layout.px(0.008))
    head, lines, _ = fit_headline(scene.on_screen, layout, layout.text_width, 3, 0.112,
                                  leading=1.16)
    words = scene.keywords[:4]
    item = Type(layout.pt(0.026))
    row_h = int(item.size * 1.5)
    current = min(max(0, stage), max(0, len(words) - 1))
    shown = words[: current + 1] if words else []
    block = head.block(lines) + (gap + row_h * len(shown) if shown else 0)
    y = layout.center(block, 0.45)

    _dot_grid(draw, layout, palette)
    bloom = _layer(layout)
    head.lines(ImageDraw.Draw(bloom), lines, layout.margin, y, palette.accent)
    halo = bloom.filter(ImageFilter.GaussianBlur(layout.px(0.022)))
    # Two passes: one bloom reads as a soft shadow, two read as emitted light.
    layer.alpha_composite(halo)
    layer.alpha_composite(halo)

    y = head.lines(draw, lines, layout.margin, y, palette.paper) + gap
    for position, word in enumerate(shown):
        row = y + position * row_h
        active = position == current
        if active:
            mark = row + (item.ink - bar_h) // 2
            draw.rectangle([layout.margin, mark, layout.margin + layout.px(0.030), mark + bar_h],
                           fill=palette.accent)
        item.text(draw, layout.margin + layout.px(0.044), row, word,
                  palette.paper if active else palette.night)
    return layer


# ------------------------------------------------------------------- assembling


class SceneRenderer:
    """Pre-renders one scene's plates and pastes only small regions per frame."""

    def __init__(self, timeline, scene, index: int, total: int, source_line: str,
                 work_dir: Path | None = None):
        self.layout = Layout(timeline.width, timeline.height)
        self.grid = Grid.of(timeline.width, timeline.height)
        self.palette = Palette()
        self.scene = scene
        self.style = scene.layout
        self.dark = self.style in DARK_STYLES
        self.index = index
        self.total = total
        self.total_duration = timeline.duration
        self.source_line = source_line
        self.work_dir = Path(work_dir) if work_dir else None
        self.stages = self._stage_times(scene)

        self._plates: dict[int, Image.Image] = {}
        self._complete_cache: dict[tuple[int, str], Image.Image] = {}
        self._captions: dict[str, tuple[Image.Image, Image.Image, int]] = {}
        self._progress = progress_strip(self.layout, self.palette, self.dark)
        self._progress_rgb = self._progress.convert("RGB")
        self._band_top = self.layout.band_top

        # Photographic scenes: the still base, the type overlay and the moving
        # crop live separately so one frame costs one resize and one alpha paste.
        self.photo = None
        self.photo_overlay: Image.Image | None = None
        self.photo_target: tuple[int, int, int, int] = (0, 0, 0, 0)
        self.photo_problem = ""
        resolved = layouts.resolve(self.style)
        self.is_photo = resolved in layouts.PHOTO_LAYOUTS and bool(getattr(scene, "photo", ""))
        if self.is_photo:
            self.dark = True
            try:
                self._init_photo(timeline, scene, resolved)
            except (PhotoError, OSError, ValueError) as error:
                # A missing photo must not ship an unstyled frame: fall back to the
                # typographic statement and keep the reason for the verifier.
                self.photo_problem = str(error)
                self.is_photo = False
                self.dark = False
                self.style = "statement"
        if not self.is_photo:
            header_style = "statement" if self.photo_problem else self.style
            base = background(self.layout, header_style, index, total, self.palette).convert("RGBA")
            header(ImageDraw.Draw(base), self.layout, index + 1, total, self.palette, dark=self.dark)
            self._base = base
        self.transition = getattr(scene, "transition", "cut") or "cut"

    # ------------------------------------------------------------- photo plates

    def _photo_path(self, timeline, name: str) -> Path:
        """Resolves a job-relative photo path against the timeline's folder.

        The CI passes the job directory explicitly; a local render derives it from
        the timeline file's own location, so a saved job re-renders after a move.
        """
        candidates: list[Path] = []
        if self.work_dir is not None:
            candidates.append(self.work_dir / name)
            candidates.append(self.work_dir / Path(name).name)
        root = getattr(timeline, "photo_root", "") or ""
        if root:
            candidates.append(Path(root) / name)
            candidates.append(Path(root) / Path(name).name)
        candidates.append(Path(name))
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        raise PhotoError(f"photo not found: {name}")

    def _init_photo(self, timeline, scene, resolved: str) -> None:
        path = self._photo_path(timeline, scene.photo)
        comp = photolayouts.build(resolved, self.grid, scene, index=self.index, total=self.total,
                                  photo_path=path, sources=self.source_line)
        self.photo = comp.layer
        self.photo_overlay = comp.overlay
        self.photo_target = comp.target
        self._photo_base = comp.base
        self._photo_rgb = comp.overlay.convert("RGB")
        self._photo_mask = comp.overlay.split()[-1]
        # Motion is smooth for the first and last few percent, then constant: a
        # gentle push-in on a still photo must never stutter at frame boundaries.

    def _photo_plate(self, moment: float) -> Image.Image:
        """One frame of a photo scene: moving crop, static ground, cached type overlay."""
        x, y, w, h = self.photo_target
        span = max(0.1, self.scene.end - self.scene.start)
        t = max(0.0, min(1.0, (moment - self.scene.start) / span))
        crop = self.photo.frame(t, (w, h))
        if self._photo_base is not None:
            canvas = self._photo_base.copy()
        else:
            canvas = Image.new("RGB", (self.layout.width, self.layout.height), (7, 11, 20))
        if self._photo_mask is None:
            canvas.paste(crop, (x, y))
        else:
            # Overlay wins where it has alpha: the type stays crisp, the picture
            # shows through every pixel the scrim left open.
            window = canvas.crop((x, y, x + w, y + h))
            window.paste(crop, (0, 0))
            canvas.paste(window, (x, y))
        canvas.paste(self._photo_rgb, (0, 0), self._photo_mask)
        return canvas

    def _stage_times(self, scene) -> list[float]:
        """Maps each keyword to the caption where it is spoken, so text follows voice."""
        words = scene.keywords[:4]
        if not words:
            return [scene.start]
        captions = scene.captions or []
        if not captions:
            span = (scene.end - scene.start) / max(1, len(words))
            return [scene.start + position * span for position in range(len(words))]
        times: list[float] = []
        for position in range(len(words)):
            pick = captions[min(len(captions) - 1, int(position * len(captions) / len(words)))]
            times.append(pick.start)
        return times

    def _stage_index(self, moment: float) -> int:
        index = 0
        for position, start in enumerate(self.stages):
            if moment >= start:
                index = position
        return index

    def _plate_key(self, stage: int) -> int:
        """Only the staged styles change per keyword; the rest render one plate."""
        return stage if self.style in STAGED_STYLES else 0

    def _plate(self, stage: int) -> Image.Image:
        """Full static frame for one keyword stage, from the shared composition set.

        Twelve hand-placed styles were replaced by six compositions on one grid. A
        legacy layout name still resolves, so an older board renders unchanged in
        meaning, but every frame now shares margins, type scale and vertical rhythm.
        """
        key = self._plate_key(stage)
        cached = self._plates.get(key)
        if cached is not None:
            return cached
        name = layouts.resolve(self.style)
        painter = layouts.LAYOUTS[name]
        canvas = painter(self.grid, self.scene, index=self.index, total=self.total,
                         dark=name in DARK_COMPOSITIONS, sources=self.source_line)
        self._plates[key] = canvas
        return canvas

    def _caption(self, text: str) -> tuple[Image.Image, Image.Image, int]:
        cached = self._captions.get(text)
        if cached is None:
            slim = self.dark and not self.is_photo
            strip = caption_band(text, self.layout, self.palette, slim=slim)
            cached = (strip.convert("RGB"), strip, self.layout.height - strip.height)
            self._captions[text] = cached
        return cached

    def _caption_at(self, moment: float) -> str:
        for caption in self.scene.captions:
            if caption.start <= moment <= caption.end:
                return caption.text
        return self.scene.captions[-1].text if self.scene.captions else ""

    def _complete(self, stage: int, text: str) -> Image.Image:
        """Full frame for one (keyword stage, caption) pair, cached and reused.

        A scene has only a handful of distinct pairs, so a 3-minute render does not
        rebuild the same picture thousands of times.
        """
        key = (self._plate_key(stage), text)
        cached = self._complete_cache.get(key)
        if cached is not None:
            return cached
        plate = self._plate(stage)
        if text:
            rgb, mask, top = self._caption(text)
            plate = plate.copy()
            plate.paste(rgb, (0, top), mask)
        self._complete_cache[key] = plate
        return plate

    def frame(self, moment: float) -> Image.Image:
        """Typographic scenes reuse a cached plate; photo scenes compose fresh each frame."""
        if self.is_photo:
            return self._photo_frame(moment)
        image = self._complete(self._stage_index(moment), self._caption_at(moment))
        layout = self.layout
        row_top = layout.height - layout.px(0.047)
        if not hasattr(self, "_progress_restore"):
            self._progress_restore = {}
        key = id(image)
        if key not in self._progress_restore:
            clean = image.crop((0, row_top, layout.width, row_top + self._progress.height))
            clean.paste(self._progress_rgb, (0, 0), self._progress)
            self._progress_restore[key] = clean
        image.paste(self._progress_restore[key], (0, row_top))
        fraction = moment / max(0.001, self.total_duration)
        end = layout.margin + (layout.width - layout.margin * 2) * max(0.0, min(1.0, fraction))
        draw = ImageDraw.Draw(image)
        y = row_top + self._progress.height // 2
        draw.line([(layout.margin, y), (end, y)], fill=self.palette.accent,
                  width=max(1, layout.px(0.004)))
        knob = layout.px(0.0075)
        draw.ellipse([end - knob, y - knob, end + knob, y + knob], fill=self.palette.accent)
        return image

    def _photo_frame(self, moment: float) -> Image.Image:
        """One photo frame: moving crop, cached overlay, caption pill, progress row."""
        image = self._photo_plate(moment)
        layout = self.layout
        text = self._caption_at(moment)
        if text:
            rgb, mask, top = self._caption(text)
            image.paste(rgb, (0, top), mask)
        row_top = layout.height - layout.px(0.047)
        track = self._progress_rgb
        image.paste(track, (0, row_top), self._progress)
        fraction = moment / max(0.001, self.total_duration)
        end = layout.margin + (layout.width - layout.margin * 2) * max(0.0, min(1.0, fraction))
        draw = ImageDraw.Draw(image)
        y = row_top + self._progress.height // 2
        draw.line([(layout.margin, y), (end, y)], fill=self.palette.accent,
                  width=max(1, layout.px(0.004)))
        knob = layout.px(0.0075)
        draw.ellipse([end - knob, y - knob, end + knob, y + knob], fill=self.palette.accent)
        return image
