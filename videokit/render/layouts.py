"""Five compositions built on one grid.

The previous renderer had twelve styles, each placing its own text at its own
coordinates. Two adjacent frames could differ in margin, in type size and in
vertical placement, which is why a cut felt restless rather than designed. This
module keeps the five treatments that actually do different work and builds every
one of them from the same grid, the same stack and the same type scale.

The five, and what each is *for*:

* **statement** — the default. One claim, set large, with a rule and support line.
  Used for a plain assertion; the calmest and most common frame.
* **contrast** — two things on either side of a rule. Used when the content is a
  comparison: before/after, A/B, cost/benefit.
* **list** — numbered points in a column. Used when the content genuinely
  enumerates ("three reasons"), so the numbering carries meaning.
* **quote** — one sentence alone in a large measure, with attribution. Used for a
  direct claim worth isolating; deliberately has no support text.
* **cover** — the opening frame. A topic label, an oversized title and the series
  mark; distinct from `statement` by its scale and its empty lower half.

A sixth role, **closing**, is the end card: the takeaway plus the sources. It is a
layout because its content is different, not because its look is.

Every composition returns a layer the size of the frame. Decoration is drawn first
and clipped to the body, then the stack is placed on the grid, so decoration can
never overlap type.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from PIL import Image, ImageDraw

from .grid import Grid, Stack, dots, glow_band, hairline, masthead, panel, rule
from .palette import ACCENT, DEEP, HAIRLINE, INK, MIST, MUTED, NIGHT, PAPER, WASH

# Words that must not be split across lines. A cover or headline is read as a whole
# phrase, so breaking inside 数量级 reads as a typo even though Chinese permits it.
GLUED = (
    "数量级", "处理器", "数据中心", "人工智能", "机器学习", "大模型", "小芯片",
    "晶体管", "供应链", "摩尔定律", "算法", "架构", "算力", "显存", "带宽",
    "推理", "训练", "参数", "能效", "良率", "制程", "封装", "生态", "开源",
)
NO_LINE_START = set("，。！？；：、,.;:!?）)」』”’%")
NO_LINE_END = set("（(「『“‘")


@dataclass
class Block:
    """Wrapped type ready to draw: the face, the lines and the leading."""

    image: Image.Image
    height: int


def _probe():
    return ImageDraw.Draw(Image.new("RGB", (8, 8)))


LATIN_RUN = re.compile(r"[A-Za-z0-9]")

def _inside_latin(text: str, index: int) -> bool:
    """Whether a break at `index` would split a Latin word or a model number.

    Chinese may break between any two characters, but `H100` split into `H10` + `0`
    reads as a typo — the same reason a URL or `RTX 4090` is kept whole.
    """
    left = text[index - 1] if index > 0 else ""
    right = text[index] if index < len(text) else ""
    if not (LATIN_RUN.match(left) and LATIN_RUN.match(right)):
        return False
    return True


def break_points(text: str) -> list[int]:
    """Indices where a line may end: after punctuation, space, or between words."""
    allowed: list[int] = []
    for index in range(1, len(text)):
        left, right = text[index - 1], text[index]
        if right in NO_LINE_START or left in NO_LINE_END:
            continue
        if left == " " or left in "，。！？；：、,.;:!?）)」』”：":
            allowed.append(index)
            continue
        if inside_glued(text, index) or _inside_latin(text, index):
            continue
        allowed.append(index)
    return allowed


def inside_glued(text: str, index: int) -> bool:
    for word in GLUED:
        for start in range(max(0, index - len(word) + 1), index):
            if text.startswith(word, start) and start < index < start + len(word):
                return True
    return False


def _glued_unit(text: str, start: int) -> int:
    for word in GLUED:
        if text.startswith(word, start):
            return len(word)
    return 1


def greedy(text: str, font, width: int, allowed: list[int]) -> list[str]:
    probe = _probe()
    lines: list[str] = []
    start = 0
    while start < len(text):
        best = -1
        for point in allowed:
            if point <= start:
                continue
            if probe.textlength(text[start:point], font=font) <= width:
                best = point
            else:
                break
        if best <= start:
            best = start + _glued_unit(text, start)
        lines.append(text[start:best].strip())
        start = best
    return [line for line in lines if line]


def wrap(text: str, font, width: int) -> list[str]:
    """Breaks at legal points, choosing the best balance among real options.

    The search is over complete partitions, not over widths. Narrowing the measure
    only ever moves a break by one character, so it cannot jump over a word to
    avoid an orphan; choosing among all partitions that fit the given line count
    can. Partitions are enumerated depth-first with the widest line first, which is
    what keeps the search small for headlines of a dozen characters.
    """
    probe = _probe()
    text = " ".join(str(text or "").split())
    if not text:
        return []
    if probe.textlength(text, font=font) <= width:
        return [text]
    allowed = set(break_points(text)) | {len(text)}
    greedy_lines = greedy(text, font, width, sorted(allowed))
    limit = len(greedy_lines)

    best: list[str] | None = None
    best_score: tuple[int, float] | None = None

    def walk(start: int, lines: list[str]) -> None:
        nonlocal best, best_score
        if best is not None and len(lines) >= len(best):
            # Already cannot beat the incumbent on line count.
            if len(lines) > len(best):
                return
        if start >= len(text):
            if len(lines) > limit or not lines:
                return
            score = _score(lines, probe, font)
            if best_score is None or score < best_score:
                best, best_score = list(lines), score
            return
        if len(lines) >= limit:
            return
        placed = False
        for point in sorted(point for point in allowed if point > start):
            slice_text = text[start:point]
            if probe.textlength(slice_text, font=font) > width:
                break
            placed = True
            lines.append(slice_text)
            walk(point, lines)
            lines.pop()
        if not placed:
            # Nothing fits: let the caller shrink the type rather than split a word.
            return

    walk(0, [])
    return best or greedy_lines


def _score(lines: list[str], probe, font) -> tuple[int, float]:
    """Lower is better. First key: how many lines are too short to read as a line."""
    widths = [probe.textlength(line, font=font) for line in lines]
    average = sum(widths) / max(1, len(widths))
    uneven = sum(abs(value - average) for value in widths) / max(1, len(widths))
    ragged = abs(widths[-1] - average) * 0.6 if widths else 0.0
    stray = sum(1 for line in lines if len(line.strip()) <= 2)
    return (stray, uneven + ragged)


def ink_top(font, reference: str = "国") -> int:
    return font.getbbox(reference)[1]


def draw_text(draw: ImageDraw.ImageDraw, font, x: int, y: int, text: str, fill) -> int:
    draw.text((x, y - ink_top(font)), text, font=font, fill=fill)
    return y + int(font.size * 1.30)


def fit(text: str, grid: Grid, width: int, height: int, start: int, floor: int,
        *, weight: str = "regular", max_lines: int = 3, leading: float = 1.30):
    """Largest size at which the whole text fits, keeping every character.

    Shrinking is always preferred to truncating: a headline that ends mid-word is a
    worse failure than a headline one step smaller.
    """
    from .fonts import load

    size = start
    while size > floor:
        font = load(size, weight)
        lines = wrap(text, font, width)
        lead = int(size * leading)
        if len(lines) <= max_lines and len(lines) * lead <= height:
            return font, lines, lead
        size = int(size * 0.95)
    font = load(floor, weight)
    return font, wrap(text, font, width)[:max_lines], int(floor * leading)


def lines_height(lines: list[str], lead: int) -> int:
    return max(1, len(lines)) * lead


def draw_lines(draw: ImageDraw.ImageDraw, font, lines: list[str], x: int, y: int,
               fill, lead: int) -> int:
    for index, line in enumerate(lines):
        draw_text(draw, font, x, y + index * lead, line, fill)
    return y + lines_height(lines, lead)


# ------------------------------------------------------------------ grounds


def ground(grid: Grid, dark: bool, *, mark: bool = False) -> Image.Image:
    """Paper or deep ground with one soft light; the light never touches the caption."""
    base = Image.new("RGB", (grid.width, grid.height), DEEP if dark else PAPER)
    if mark:
        glow = glow_band(grid, (0.74, 0.30), grid.unit * 0.55,
                         ACCENT if dark else (255, 255, 255), 46 if dark else 30)
        base = Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")
    return base


# ------------------------------------------------------------------ compositions


def _chrome(grid: Grid, canvas: Image.Image, index: int, total: int, dark: bool) -> None:
    """Masthead: mark, series name, counter, one hairline. Same in every layout."""
    draw = ImageDraw.Draw(canvas)
    ink = PAPER if dark else INK
    quiet = NIGHT if dark else MUTED
    face = _font(max(grid.scale.micro, 13), "bold")
    counter = _font(max(grid.scale.micro, 13), "regular")
    y = int(round(grid.unit * 0.058))
    mark = max(8, int(round(grid.unit * 0.011)))
    draw.rectangle([grid.margin, y + face.size // 3,
                    grid.margin + mark, y + face.size // 3 + mark], fill=ACCENT)
    draw_text(draw, face, grid.margin + mark + grid.gap(0.7), y, "知识速览", ink)
    label = f"{index:02d} / {total:02d}"
    draw_text(draw, counter, grid.width - grid.margin - int(counter.size * 3.0), y,
              label, quiet)
    draw.line([(grid.margin, grid.rule_y), (grid.width - grid.margin, grid.rule_y)],
              fill=(ink if dark else HAIRLINE), width=max(1, int(grid.unit * 0.0018)))


def statement(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
              sources: str = "") -> Image.Image:
    """One claim, set as large as it fits, with a rule and a support line."""
    canvas = ground(grid, dark, mark=True)
    _chrome(grid, canvas, index, total, dark)
    draw = ImageDraw.Draw(canvas)
    ink, quiet = (PAPER, NIGHT) if dark else (INK, MUTED)
    body_span = grid.body_bottom - grid.body_top
    # A portrait frame has vertical room to spare, so the headline is allowed to run
    # to two or three lines at a display size. One short line at 90px looks timid on
    # a 1920px frame; two lines at 150px fills it and is easier to read on a phone.
    if grid.portrait:
        head_size = int(grid.scale.display * 2.0)
        budget = int(body_span * 0.46)
        max_lines = 3
    else:
        head_size = int(grid.scale.display * 1.15)
        budget = int(body_span * 0.72)
        max_lines = 2
    font, lines, lead = fit(scene.on_screen, grid, grid.text_width, budget, head_size,
                            max(grid.scale.lead, int(head_size * 0.42)),
                            weight="bold", max_lines=max_lines, leading=1.22)
    support = ""
    if scene.keywords:
        support = "  ·  ".join(scene.keywords[:3])

    rule_h = max(2, int(grid.unit * 0.004))
    gap_a, gap_b = grid.gap(1.6), grid.gap(1.2)
    block = lines_height(lines, lead) + gap_a + rule_h
    if support:
        block += gap_b + int(grid.scale.body * 1.35)
    top = grid.stack_top(block, 0.42)
    y = draw_lines(draw, font, lines, grid.margin, top, ink, lead)
    y += gap_a
    rule(draw, grid, y)
    if support:
        body = _font(grid.scale.body)
        draw_text(draw, body, grid.margin, y + rule_h + gap_b, support, quiet)
    return canvas


def contrast(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
             sources: str = "") -> Image.Image:
    """Two things across a dividing rule: the claim on one side, the change on the other.

    The split follows the frame. Landscape has room for a side-by-side comparison, so
    the rule is vertical and the two sides sit next to each other. Portrait does not:
    a vertical rule on a 9:16 frame leaves two narrow columns and pushes the type down
    to a size nobody reads on a phone, so the rule goes horizontal and the two halves
    stack. Same idea, different axis.
    """
    canvas = ground(grid, dark, mark=True)
    _chrome(grid, canvas, index, total, dark)
    draw = ImageDraw.Draw(canvas)
    ink, quiet = (PAPER, NIGHT) if dark else (INK, MUTED)
    words = scene.keywords[:2]
    body_span = grid.body_bottom - grid.body_top

    if grid.portrait:
        # Stacked: the claim above, the change below, both across the full measure.
        head_size = int(grid.scale.display * 1.55)
        font, lines, lead = fit(scene.on_screen, grid, grid.text_width,
                                int(body_span * 0.34), head_size,
                                max(grid.scale.lead, int(head_size * 0.40)),
                                weight="bold", max_lines=3, leading=1.22)
        rule_h = max(2, int(grid.unit * 0.003))
        gap = grid.gap(1.8)
        chip_lead = int(grid.scale.lead * 1.5)
        block = (lines_height(lines, lead) + gap + rule_h +
                 (gap + len(words) * chip_lead if words else 0))
        top = grid.stack_top(block, 0.42)
        y = draw_lines(draw, font, lines, grid.margin, top, ink, lead)
        y += gap
        draw.rectangle([grid.margin, y, grid.width - grid.margin, y + rule_h], fill=HAIRLINE)
        y += rule_h + gap
        if words:
            size, floor = grid.scale.lead, max(grid.scale.body, 18)
            for position, word in enumerate(words):
                face, chip_lines, chip_lead = fit(word, grid, grid.text_width,
                                                  int(grid.unit * 0.20), size, floor,
                                                  weight="bold", max_lines=2)
                colour = ACCENT if position == 0 else quiet
                draw_lines(draw, face, chip_lines, grid.margin, y, colour, chip_lead)
                y += max(chip_lead, lines_height(chip_lines, chip_lead)) + grid.gap(0.8)
        return canvas

    # Landscape: the rule is vertical, and both sides fill their column.
    split = grid.margin + int(grid.content_width * 0.52)
    draw.rectangle([split, grid.body_top + int(grid.unit * 0.04),
                    split + max(2, int(grid.unit * 0.002)),
                    grid.body_bottom - int(grid.unit * 0.04)], fill=HAIRLINE)

    left_width = split - grid.margin - grid.gap(1.4)
    font, lines, lead = fit(scene.on_screen, grid, left_width, int(body_span * 0.66),
                            int(grid.scale.display * 1.25),
                            max(grid.scale.lead, int(grid.scale.display * 0.42)),
                            weight="bold", max_lines=4, leading=1.24)
    left_h = lines_height(lines, lead)
    top = grid.stack_top(left_h, 0.46)
    draw_lines(draw, font, lines, grid.margin, top, ink, lead)

    right_x = split + grid.gap(1.6)
    right_width = grid.width - grid.margin - right_x
    if words:
        # Scale the pair to the column: two labels at 30px in a 700px column read as
        # a footnote next to a 100px headline.
        size = max(grid.scale.lead, int(grid.scale.display * 0.62))
        floor = max(grid.scale.body, 18)
        gap = int(grid.unit * 0.06)
        row_h = int(size * 1.35)
        block = len(words) * row_h + gap * (len(words) - 1)
        y = grid.stack_top(block, 0.46)
        for position, word in enumerate(words):
            face, chip_lines, chip_lead = fit(word, grid, right_width, row_h * 2,
                                              size, floor, weight="bold", max_lines=2)
            colour = ACCENT if position == 0 else quiet
            draw_lines(draw, face, chip_lines, right_x, y, colour, chip_lead)
            y += max(row_h, lines_height(chip_lines, chip_lead)) + gap
    return canvas


def listing(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
            sources: str = "") -> Image.Image:
    """Numbered points, sized to fill the body. The numbering is real: one per point.

    A list on a 1920px frame at 30px type reads as a footnote. The whole block is
    sized as a unit instead: pick the largest scale at which the title and every
    point fit together, so the frame is filled without any single element growing
    out of proportion.
    """
    canvas = ground(grid, dark, mark=False)
    _chrome(grid, canvas, index, total, dark)
    draw = ImageDraw.Draw(canvas)
    ink, quiet = (PAPER, NIGHT) if dark else (INK, MUTED)
    points = [str(point) for point in (scene.keywords[:4] or [scene.on_screen])]
    body_span = grid.body_bottom - grid.body_top

    def measure(scale: float):
        """Try one scale, return the drawn geometry or None when it does not fit."""
        title_size = int(grid.scale.lead * scale)
        point_size = int(grid.scale.body * scale)
        title_font = _font(title_size, "bold")
        title_lines = wrap(scene.on_screen, title_font, grid.text_width)
        if len(title_lines) > 2:
            return None
        title_lead = int(title_size * 1.26)
        point_lead = int(point_size * 1.40)
        column = grid.margin + int(grid.unit * 0.075)
        rows = []
        for point in points:
            face = _font(point_size)
            rows_lines = wrap(point, face, grid.width - grid.margin - column)
            if len(rows_lines) > 2:
                return None
            rows.append((point, rows_lines, max(point_lead, len(rows_lines) * point_lead)))
        row_gap = int(point_size * 0.55)
        height = (lines_height(title_lines, title_lead) + int(title_size * 1.1)
                  + sum(row[2] for row in rows) + row_gap * (len(rows) - 1))
        if height > body_span * 0.94:
            return None
        return dict(title_font=title_font, title_lines=title_lines, title_lead=title_lead,
                    point_size=point_size, point_lead=point_lead, column=column,
                    rows=rows, row_gap=row_gap, height=height)

    chosen = None
    scale = 2.6
    while scale > 0.7:
        found = measure(scale)
        if found:
            chosen = found
            break
        scale -= 0.08
    if chosen is None:
        chosen = measure(0.7) or dict(title_font=_font(grid.scale.lead, "bold"),
                                      title_lines=[scene.on_screen],
                                      title_lead=int(grid.scale.lead * 1.26),
                                      point_size=grid.scale.body,
                                      point_lead=int(grid.scale.body * 1.40),
                                      column=grid.margin + int(grid.unit * 0.075),
                                      rows=[], row_gap=0, height=0)

    top = grid.stack_top(chosen["height"], 0.44)
    y = draw_lines(draw, chosen["title_font"], chosen["title_lines"], grid.margin, top,
                   ink, chosen["title_lead"])
    y += int(chosen["title_font"].size * 0.9)
    rule(draw, grid, y, width=0.10)
    y += int(chosen["title_font"].size * 0.9)

    number_font = _font(max(13, int(chosen["point_size"] * 0.62)), "bold")
    point_font = _font(chosen["point_size"])
    for position, (point, point_lines, row_height) in enumerate(chosen["rows"], start=1):
        draw_text(draw, number_font, grid.margin, y + int(chosen["point_size"] * 0.10),
                  f"{position:02d}", ACCENT)
        draw_lines(draw, point_font, point_lines, chosen["column"], y, ink,
                   chosen["point_lead"])
        y += row_height + chosen["row_gap"]
    return canvas


def quote(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
          sources: str = "") -> Image.Image:
    """One sentence alone, in a wide measure. No support text, by design."""
    canvas = ground(grid, dark, mark=True)
    draw = ImageDraw.Draw(canvas)
    _chrome(grid, canvas, index, total, dark)
    ink = PAPER if dark else INK
    text = scene.on_screen
    width = int(grid.content_width * 0.88)
    body_span = grid.body_bottom - grid.body_top
    # A quote is the one frame with nothing else on it, so the type carries it: it
    # starts well above the display step and is allowed three lines.
    start = int(grid.scale.display * (2.1 if grid.portrait else 1.55))
    font, lines, lead = fit(text, grid, width, int(body_span * 0.66), start,
                            max(grid.scale.lead, int(start * 0.34)),
                            weight="bold", max_lines=3, leading=1.34)
    block = lines_height(lines, lead)
    top = grid.stack_top(block, 0.44)
    x = grid.margin + int((grid.content_width - width) * 0.16)
    draw.rectangle([x - grid.gap(1.2), top + int(grid.unit * 0.010),
                    x - grid.gap(1.2) + max(3, int(grid.unit * 0.005)),
                    top + block - int(grid.unit * 0.010)], fill=ACCENT)
    draw_lines(draw, font, lines, x, top, ink, lead)
    return canvas


def cover(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
          sources: str = "") -> Image.Image:
    """Opening frame: an eyebrow, an oversized title, and quiet space below."""
    canvas = ground(grid, dark, mark=True)
    draw = ImageDraw.Draw(canvas)
    _chrome(grid, canvas, index, total, dark)
    ink, quiet = (PAPER, NIGHT) if dark else (INK, MUTED)
    eyebrow = _font(max(grid.scale.micro, 13), "bold")
    draw_text(draw, eyebrow, grid.margin, grid.body_top, "先看证据，再下结论", ACCENT)

    top = grid.body_top + int(grid.unit * 0.075)
    font, lines, lead = fit(scene.on_screen, grid, grid.text_width,
                            int((grid.body_bottom - grid.body_top) * 0.52),
                            int(grid.scale.display * 1.16), max(grid.scale.lead, 22),
                            weight="bold", max_lines=3)
    y = draw_lines(draw, font, lines, grid.margin, top, ink, lead)
    y += grid.gap(1.8)
    rule(draw, grid, y, width=0.16)
    if scene.keywords:
        body = _font(grid.scale.body)
        draw_text(draw, body, grid.margin, y + grid.gap(1.4),
                  "  ·  ".join(scene.keywords[:3]), quiet)
    return canvas


def closing(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
            sources: str = "") -> Image.Image:
    """End card: the takeaway, then the sources it can be checked against."""
    canvas = ground(grid, dark, mark=False)
    draw = ImageDraw.Draw(canvas)
    _chrome(grid, canvas, index, total, dark)
    ink, quiet = (PAPER, NIGHT) if dark else (INK, MUTED)
    eyebrow = _font(max(grid.scale.micro, 13), "bold")
    draw.rectangle([grid.margin, grid.body_top,
                    grid.margin + int(grid.unit * 0.055),
                    grid.body_top + max(3, int(grid.unit * 0.006))], fill=ACCENT)
    draw_text(draw, eyebrow, grid.margin, grid.body_top + grid.gap(1.0), "核对来源", ACCENT)

    font, lines, lead = fit(scene.on_screen, grid, grid.text_width,
                            int((grid.body_bottom - grid.body_top) * 0.40),
                            int(grid.scale.display * 0.72), max(grid.scale.lead, 18),
                            weight="bold", max_lines=3)
    y = draw_lines(draw, font, lines, grid.margin,
                   grid.body_top + grid.gap(3.0), ink, lead)
    y += grid.gap(1.4)

    cleaned = re.sub(r"^信息来源[:：]\s*", "", sources or "")
    parts = [part.strip() for part in re.split(r"[、，；;]", cleaned) if part.strip()]
    body = _font(grid.scale.body)
    source_lines = wrap("、".join(dict.fromkeys(parts)) or "见 sources.md", body,
                        grid.content_width - grid.gap(2.0))
    source_lines = source_lines[:6]
    pad = grid.gap(1.8)
    height = pad * 2 + lines_height(source_lines, int(body.size * 1.40))
    if y + height > grid.body_bottom:
        y = grid.body_bottom - height
    panel(draw, grid, grid.margin, y, grid.content_width, height, dark=dark)
    draw_lines(draw, body, source_lines, grid.margin + pad, y + pad, quiet,
               int(body.size * 1.40))
    return canvas


from .fonts import load as _load  # noqa: E402  (after the module constants)


def _font(size: int, weight: str = "regular"):
    return _load(max(1, int(size)), weight)


def stat(grid: Grid, scene, *, index: int, total: int, dark: bool = False,
         sources: str = "") -> Image.Image:
    """One figure, set as large as the frame allows: the number is the sentence.

    A statistics scene exists because a quantity carries the point (35%, 2 nm,
    three times). Words around it stay quiet; the figure owns the frame.
    """
    canvas = ground(grid, dark, mark=True)
    _chrome(grid, canvas, index, total, dark)
    draw = ImageDraw.Draw(canvas)
    ink, quiet = (PAPER, NIGHT) if dark else (INK, MUTED)
    body_span = grid.body_bottom - grid.body_top

    tokens = _stat_tokens(scene.on_screen)
    if not tokens:
        return statement(grid, scene, index=index, total=total, dark=dark, sources=sources)
    figure, unit, tail = tokens
    figure_w = int(grid.content_width * 0.90)
    start = int(grid.scale.display * (3.4 if not grid.portrait else 3.0))
    floor = max(grid.scale.display, 54)
    font, lines, lead = fit(figure, grid, figure_w, int(body_span * 0.50), start, floor,
                            weight="bold", max_lines=2, leading=1.02)
    widest = max(_probe().textlength(line, font=font) for line in lines)

    unit_font = None
    if unit:
        unit_font = _font(max(grid.scale.lead, int(font.size * 0.24)), "bold")
        if widest + grid.gap(1.0) + _probe().textlength(unit, font=unit_font) > grid.content_width:
            unit_font = _font(max(int(grid.scale.lead * 0.8), int(font.size * 0.15)), "bold")
    unit_block = int(unit_font.size * 1.25) if unit_font else 0

    tail_lines: list[str] = []
    tail_font = _font(int(grid.scale.body * 1.06))
    tail_lead = int(tail_font.size * 1.42)
    if tail:
        tail_lines = wrap(tail, tail_font, grid.text_width)[:2]

    gap_a = grid.gap(1.6)
    rule_h = max(3, int(grid.unit * 0.006))
    fig_h = lines_height(lines, lead)
    block = max(fig_h, unit_block) + gap_a + rule_h
    if tail_lines:
        block += gap_a + lines_height(tail_lines, tail_lead)

    top = grid.stack_top(block, 0.40)
    draw_lines(draw, font, lines, grid.margin, top, ink, lead)
    if unit_font and unit:
        # Optically a unit is a caption to the numeral: it sits near the figure's
        # baseline, not at the bottom of its leading box. Half a step up reads right.
        unit_top = top + max(0, int(fig_h - unit_block - unit_font.size * 0.16))
        draw_text(draw, unit_font, grid.margin + int(widest) + grid.gap(0.9), unit_top, unit, ACCENT)
    y = top + max(fig_h, unit_block) + gap_a
    rule(draw, grid, y)
    y += rule_h + gap_a
    if tail_lines:
        draw_lines(draw, tail_font, tail_lines, grid.margin, y, quiet, tail_lead)
    return canvas


def _stat_tokens(text: str) -> tuple[str, str, str] | None:
    """Splits a headline into figure, unit and the words that frame it.

    "35% 的成本" -> ("35", "%", "的成本"); "2 纳米" -> ("2", "纳米", "").
    Returns None when the headline has no figure at all, so the caller falls
    back to a plain statement rather than inventing one.
    """
    raw = " ".join(str(text or "").split())
    match = re.search(r"([0-9]+(?:[.,][0-9]+)?)(\s*)(%|％|倍|纳米|微米|毫米|公里|千米|米|kg|GB|TB|MB|kW|W|V|A|MHz|GHz|nm|mm|ms|s|x|×)?", raw)
    if not match:
        return None
    number = match.group(1)
    unit = (match.group(3) or "").strip()
    before = raw[:match.start()].strip()
    after = raw[match.end():].strip()
    tail = (before + (" " if before and after else "") + after).strip(" ，,。")
    # A frame reads "35% 成本来自封装", not "35% 的 成本来自封装": the numeral already
    # owns the sentence, so a leading particle would start the support line mid-phrase.
    tail = re.sub(r"^[的的是为占达约有]", "", tail).strip()
    if not tail and not unit:
        return None
    return number, unit, tail


LAYOUTS = {
    "statement": statement,
    "stat": stat,
    "contrast": contrast,
    "list": listing,
    "quote": quote,
    "cover": cover,
    "closing": closing,
}

PHOTO_LAYOUTS = ("photo_full", "photo_split", "photo_plate")

# Old names stay valid so an existing board still renders; each maps to the
# composition that does the same job, rather than silently changing meaning.
ALIASES = {
    "hook": "cover",
    "summary": "closing",
    "magazine": "cover",
    "card": "statement",
    "immersive": "statement",
    "split": "contrast",
    "kinetic": "quote",
    "echo": "quote",
    "banner": "statement",
    "chapter": "cover",
    "press": "list",
    "glow": "list",
}


def resolve(layout: str) -> str:
    """Maps a layout name (new or legacy) onto a composition."""
    name = (layout or "statement").strip().lower()
    if name in LAYOUTS or name in PHOTO_LAYOUTS:
        return name
    return ALIASES.get(name, "statement")