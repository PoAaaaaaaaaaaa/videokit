"""One typographic system for every frame.

The old renderer had twelve styles that each placed their own text, so two adjacent
frames could use different margins, different type scales and different rules. That
reads as inconsistency rather than as variety. This module replaces the ad-hoc
placement with a small, explicit grid, and every layout is built out of its parts.

The grid
--------
A frame has four horizontal zones, in fixed proportions:

* **masthead** — a mark, the series name and a scene counter, above one rule.
* **body** — the content band. Its top and bottom never move between frames.
* **caption** — the bottom strip. Nothing but the caption goes here.
* **progress** — a hairline progress track under the caption.

A layout fills the body with a *stack of blocks*: an eyebrow, a headline, an
optional support panel, and optional chips. The stack is then aligned to the grid:
vertically centred for reading frames, optically offset for display frames. Because
every layout uses the same stack, changing style changes the *treatment*, never the
geometry — so a cut does not jitter as it changes style.

Type scale
----------
One modular scale, derived from the short edge, with five steps. A layout never
invents its own size; it asks for a step. This is what stops a headline in one
style from being noticeably smaller than in the next.

Rhythm
------
Spacing is a multiple of one unit, so every gap in every layout is the same small
set of numbers. The decorative treatments (a slab, a grid of dots, a glow) are drawn
behind the stack and clipped to the body, so they can never collide with the text.
"""
from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageDraw

from .palette import ACCENT, DEEP, HAIRLINE, INK, MIST, MUTED, NIGHT, PAPER, WASH


@dataclass(frozen=True)
class Scale:
    """Five type steps, each tied to the short edge so both aspects agree."""

    micro: int      # 12pt equivalent: counters, footnotes
    caption: int    # 16pt: the burned-in caption
    body: int       # 22pt: supporting prose
    lead: int       # 30pt: sub-headlines, panel headings
    display: int    # 48pt+: the headline

    @classmethod
    def of(cls, unit: int, portrait: bool) -> "Scale":
        # Portrait has vertical room to spare, so every step runs one notch larger;
        # the grid itself does not move, only the type.
        factor = 1.18 if portrait else 1.0
        step = lambda ratio: max(1, int(round(unit * ratio * factor)))
        return cls(micro=step(0.014), caption=step(0.022), body=step(0.026),
                   lead=step(0.034), display=step(0.062))


@dataclass(frozen=True)
class Grid:
    """Fixed zones and spacing. Nothing here depends on the style being drawn."""

    width: int
    height: int
    margin: int
    rule_y: int
    body_top: int
    body_bottom: int
    caption_top: int
    progress_y: int
    unit: int
    scale: Scale

    @classmethod
    def of(cls, width: int, height: int) -> "Grid":
        portrait = height > width
        unit = min(width, height)
        margin = int(round(unit * 0.062))
        rule_y = int(round(unit * 0.112))
        # The caption band is reserved space; the body must never enter it. It is
        # sized for two caption lines at the caption type step plus breathing room,
        # measured rather than guessed, so a two-line caption always fits.
        scale = Scale.of(unit, portrait)
        line = int(round(scale.caption * 1.30))
        caption_height = line * 2 + int(round(unit * 0.055))
        progress = max(6, int(round(unit * 0.024)))
        body_top = rule_y + int(round(unit * 0.055))
        caption_top = height - caption_height
        # Keep the progress row clear of the caption band.
        progress_y = height - progress
        body_bottom = caption_top - int(round(unit * 0.020))
        return cls(width=width, height=height, margin=margin, rule_y=rule_y,
                   body_top=body_top, body_bottom=body_bottom,
                   caption_top=caption_top, progress_y=progress_y, unit=unit,
                   scale=scale)

    # ---- orientation -------------------------------------------------------

    @property
    def portrait(self) -> bool:
        return self.height > self.width

    # ---- rhythm ------------------------------------------------------------

    def gap(self, steps: float = 1.0) -> int:
        """A vertical gap in grid units. Every layout uses these, not raw pixels."""
        return int(round(self.unit * 0.020 * steps))

    @property
    def content_width(self) -> int:
        return self.width - self.margin * 2

    @property
    def text_width(self) -> int:
        """Readable measure: full width in portrait, narrower in landscape."""
        return self.content_width if self.height > self.width else int(self.content_width * 0.78)

    def centered_left(self, block_width: int) -> int:
        return (self.width - block_width) // 2

    def stack_top(self, block_height: int, bias: float = 0.46) -> int:
        """Top edge for a block, optically centred in the body.

        `bias` below 0.5 lifts a block slightly; the eye reads a mathematically
        centred block as sitting low when the lower half is empty.
        """
        span = max(0, self.body_bottom - self.body_top - block_height)
        return self.body_top + int(span * bias)


@dataclass
class Stack:
    """A vertical sequence of blocks with uniform spacing between them.

    A layout builds one of these and then draws it; it is never allowed to place a
    headline at a hard-coded y, which is what made the old styles drift apart.
    """

    items: list[tuple[str, int, int]] = None      # (kind, height, gap_after)

    def __post_init__(self) -> None:
        if self.items is None:
            self.items = []

    def add(self, kind: str, height: int, gap_after: int = 0) -> "Stack":
        self.items.append((kind, height, gap_after))
        return self

    @property
    def height(self) -> int:
        return sum(height + gap for _kind, height, gap in self.items)


# --------------------------------------------------------------------- drawing


def rule(draw: ImageDraw.ImageDraw, grid: Grid, y: int, *, colour=ACCENT,
         width: float = 0.11, thick: float = 0.004) -> None:
    draw.rectangle([grid.margin, y,
                    grid.margin + int(grid.unit * width), y + max(2, int(grid.unit * thick))],
                   fill=colour)


def hairline(draw: ImageDraw.ImageDraw, grid: Grid, y: int, *, colour=HAIRLINE,
             width: float = 1.0) -> None:
    draw.line([(grid.margin, y), (grid.width - grid.margin, y)], fill=colour,
              width=max(1, int(grid.unit * 0.0022 * width)))


def masthead(draw: ImageDraw.ImageDraw, grid: Grid, index: int, total: int, *,
             title: str = "知识速览", dark: bool = False, face=None) -> None:
    """Mark, series name, counter, one rule. Identical in every layout and aspect."""
    ink = PAPER if dark else INK
    quiet = NIGHT if dark else MUTED
    y = int(round(grid.unit * 0.072))
    mark = int(round(grid.unit * 0.012))
    draw.rectangle([grid.margin, y + (face.ink - mark) // 2 if face else y,
                    grid.margin + mark, (y + (face.ink - mark) // 2 + mark) if face else y + mark],
                   fill=ACCENT)
    if face is not None:
        face.text(draw, grid.margin + mark + grid.gap(0.6), y, title, ink)
    counter = f"{index:02d} / {total:02d}"
    if face is not None:
        width = face.width(counter)
        face.text(draw, grid.width - grid.margin - width, y, counter, quiet)
    hairline(draw, grid, grid.rule_y, colour=(ink if dark else HAIRLINE))


def panel(draw: ImageDraw.ImageDraw, grid: Grid, x: int, y: int, width: int, height: int,
          *, fill=WASH, radius: float = 0.022, dark: bool = False) -> None:
    """A support block: one rounded rectangle, one fill, no border."""
    draw.rounded_rectangle([x, y, x + width, y + height],
                           radius=int(grid.unit * radius),
                           fill=(255, 255, 255, 24) if dark else fill)


def dots(draw: ImageDraw.ImageDraw, grid: Grid, *, step: float = 0.030,
         colour=None, alpha: int = 40) -> None:
    """A quiet dot field, clipped to the body so it never touches type."""
    colour = colour or (255, 255, 255, alpha)
    spacing = max(6, int(grid.unit * step))
    radius = max(1, int(grid.unit * 0.0022))
    for y in range(grid.body_top, grid.body_bottom, spacing):
        for x in range(grid.margin, grid.width - grid.margin, spacing):
            draw.ellipse([x, y, x + radius, y + radius], fill=colour)


def glow_band(grid: Grid, centre: tuple[float, float], radius: float, colour,
              alpha: int = 60, blur: float = 0.10) -> Image.Image:
    """A soft light behind the type. Returns a layer to composite under the stack."""
    wash = Image.new("L", (max(8, grid.width // 8), max(8, grid.height // 8)), 0)
    canvas = ImageDraw.Draw(wash)
    cx = int(centre[0] * grid.width / 8)
    cy = int(centre[1] * grid.height / 8)
    r = max(4, int(radius * grid.unit / 8))
    canvas.ellipse([cx - r, cy - r, cx + r, cy + r], fill=alpha)
    from PIL import ImageFilter
    wash = wash.filter(ImageFilter.GaussianBlur(grid.unit * blur / 8))
    wash = wash.resize((grid.width, grid.height), Image.BICUBIC)
    layer = Image.new("RGBA", (grid.width, grid.height), colour + (0,))
    layer.putalpha(wash)
    return layer