"""Frame composition: five editorial styles plus hook/summary, one engine for both aspects.

The template owns typography, spacing and safe areas; the model only supplies the
layout name, on-screen text, keywords and labels.

Performance matters because a 3-minute cut at 30 fps is ~5,400 frames per aspect.
So every static layer is pre-rendered once per scene *and per keyword stage*, and a
finished frame only copies that plate and pastes three small regions (caption strip,
progress bar). Full-frame alpha compositing is never repeated per frame.
"""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw

from .fonts import load

INK = (12, 18, 32)
PAPER = (247, 245, 240)
ACCENT = (255, 106, 61)
DEEP = (22, 32, 56)
MIST = (168, 184, 208)


@dataclass(frozen=True)
class Palette:
    ink: tuple[int, int, int] = INK
    paper: tuple[int, int, int] = PAPER
    accent: tuple[int, int, int] = ACCENT
    deep: tuple[int, int, int] = DEEP
    mist: tuple[int, int, int] = MIST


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


def wrap(text: str, font, max_width: int, draw: ImageDraw.ImageDraw) -> list[str]:
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
        else:
            lines.append(current)
            current = char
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


def _probe() -> ImageDraw.ImageDraw:
    return ImageDraw.Draw(Image.new("RGB", (8, 8)))


def fit(text: str, layout: Layout, max_width: int, max_lines: int, start: float,
        minimum: float = 0.5) -> tuple[object, list[str], int]:
    """Shrinks type until the text fits; returns font, wrapped lines and line height."""
    size = start
    while True:
        font = load(layout.px(size))
        lines = wrap(text, font, max_width, _probe())
        if len(lines) <= max_lines or size <= start * minimum:
            return font, lines[:max_lines], int(round(font.size * 1.34))
        size *= 0.93


def measure(font, text: str) -> int:
    return int(_probe().textlength(text, font=font))


def background(layout: Layout, style: str, scene_index: int, total: int, palette: Palette) -> Image.Image:
    """Style ground: paper for editorial styles, deep gradient for immersive ones."""
    del total
    if style not in ("immersive", "kinetic"):
        image = Image.new("RGB", (layout.width, layout.height), palette.paper)
        draw = ImageDraw.Draw(image)
        radius = int(layout.unit * 0.62)
        cx = layout.width - layout.px(0.10) if layout.portrait else layout.width - layout.px(0.16)
        cy = layout.px(0.20)
        shift = (scene_index % 3) * layout.px(0.03)
        draw.ellipse(
            [cx - radius + shift, cy - radius, cx + radius + shift, cy + radius],
            fill=(240, 236, 227),
        )
        return _grain(image)
    base = Image.new("RGB", (layout.width, layout.height), palette.deep)
    draw = ImageDraw.Draw(base)
    for y in range(layout.height):
        ratio = y / max(1, layout.height - 1)
        color = tuple(int(palette.deep[i] * (1 - 0.42 * ratio)) for i in range(3))
        draw.line([(0, y), (layout.width, y)], fill=color)
    glow = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    radius = int(layout.unit * 0.55)
    cx = int(layout.width * (0.72 if scene_index % 2 == 0 else 0.3))
    cy = int(layout.height * 0.30)
    glow_draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(*palette.accent, 40))
    merged = Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")
    return _grain(merged)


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


def header(draw: ImageDraw.ImageDraw, layout: Layout, index: int, total: int,
           palette: Palette, dark: bool = False) -> None:
    color = palette.paper if dark else palette.ink
    draw.text((layout.margin, layout.header_y), "知识速览", font=load(layout.px(0.019)), fill=color)
    counter = f"{index:02d} / {total:02d}"
    font = load(layout.px(0.017))
    draw.text((layout.width - layout.margin - measure(font, counter), layout.header_y), counter,
              font=font, fill=color)
    draw.line([(layout.margin, layout.rule_y), (layout.width - layout.margin, layout.rule_y)],
              fill=color, width=max(1, layout.px(0.0022)))


def caption_band(text: str, layout: Layout, palette: Palette, slim: bool = False) -> Image.Image:
    """Caption strip in the bottom safe area, above the progress row.

    The returned layer's height includes the reserved safe gap, so pasting it flush to
    the frame bottom keeps text clear of the progress bar.
    """
    del palette
    gap = layout.caption_bottom
    layer = Image.new("RGBA", (layout.width, gap + layout.px(0.20)), (0, 0, 0, 0))
    if not text:
        return layer
    draw = ImageDraw.Draw(layer)
    size = 0.031 if slim else 0.036
    font = load(layout.px(size))
    max_width = int(layout.content_width * (0.96 if layout.portrait else 0.78))
    lines = drop_orphans(wrap(text, font, max_width, draw))[:2]
    line_height = int(font.size * 1.45)
    block = len(lines) * line_height
    top = layer.height - gap - block
    for index, line in enumerate(lines):
        width = measure(font, line)
        x = (layout.width - width) / 2
        y = top + index * line_height
        draw.rounded_rectangle(
            [x - layout.px(0.014), y - layout.px(0.006),
             x + width + layout.px(0.014), y + line_height - layout.px(0.005)],
            radius=layout.px(0.008), fill=(12, 18, 32, 205 if not slim else 180),
        )
        draw.text((x, y), line, font=font, fill=(255, 255, 255))
    return layer


def progress_strip(layout: Layout, palette: Palette, dark: bool) -> Image.Image:
    """Thin track sized to the progress row; the fill is drawn per frame."""
    height = max(3, layout.px(0.010))
    strip = Image.new("RGBA", (layout.width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(strip)
    track = (255, 255, 255, 70) if dark else (12, 18, 32, 55)
    y = height // 2
    draw.line([(layout.margin, y), (layout.width - layout.margin, y)],
              fill=track, width=max(1, layout.px(0.004)))
    return strip


# ---------------------------------------------------------------------- styles


def _hook(layout: Layout, scene, palette: Palette) -> Image.Image:
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font, lines, line_height = fit(scene.on_screen, layout, layout.content_width, 3, 0.098)
    block = len(lines) * line_height
    y = int(layout.height * 0.38) - block // 2
    for line in lines:
        draw.text((layout.margin, y), line, font=font, fill=palette.ink)
        y += line_height
    rule_y = y + layout.px(0.030)
    draw.rectangle([layout.margin, rule_y, layout.margin + layout.px(0.16), rule_y + layout.px(0.009)],
                   fill=palette.accent)
    draw.text((layout.margin, rule_y + layout.px(0.038)), "先看证据，再下结论",
              font=load(layout.px(0.021)), fill=(122, 132, 152))
    if scene.keywords:
        chips = load(layout.px(0.019))
        draw.text((layout.margin, layout.rule_y + layout.px(0.030)),
                  " · ".join(scene.keywords[:4]), font=chips, fill=(150, 158, 174))
    return layer


def _summary(layout: Layout, scene, palette: Palette, source_line: str) -> Image.Image:
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    y = int(layout.height * 0.28)
    draw.text((layout.margin, y), "核对来源", font=load(layout.px(0.052)), fill=palette.ink)
    y += layout.px(0.082)
    draw.rectangle([layout.margin, y, layout.margin + layout.px(0.10), y + layout.px(0.007)],
                   fill=palette.accent)
    y += layout.px(0.042)
    body = load(layout.px(0.023))
    for line in wrap(source_line, body, layout.content_width, draw)[:8]:
        draw.text((layout.margin, y), line, font=body, fill=(74, 84, 102))
        y += int(body.size * 1.62)
    return layer


def _magazine(layout: Layout, scene, palette: Palette) -> Image.Image:
    """Cover style: oversized headline, offset accent slab, small index rule at the foot."""
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.text((layout.margin, layout.px(0.185)), "FEATURE", font=load(layout.px(0.017)),
              fill=palette.accent)

    font, lines, line_height = fit(scene.on_screen, layout, layout.content_width, 3, 0.118)
    y = int(layout.height * 0.31)
    for index, line in enumerate(lines):
        offset = layout.px(0.030) if index == 1 else 0
        draw.text((layout.margin + offset, y), line, font=font, fill=palette.ink)
        y += line_height

    slab_w = int(layout.content_width * 0.44)
    slab_h = int(layout.px(0.185))
    slab_x = layout.width - layout.margin - slab_w
    slab_y = y + layout.px(0.040)
    draw.rectangle([slab_x, slab_y, slab_x + slab_w, slab_y + slab_h], fill=palette.accent)
    tag = scene.keywords[0] if scene.keywords else "要点"
    tag_font, tag_lines, tag_line = fit(tag, layout, slab_w - layout.px(0.05), 2, 0.042)
    ty = slab_y + layout.px(0.032)
    for line in tag_lines:
        draw.text((slab_x + layout.px(0.026), ty), line, font=tag_font, fill=palette.ink)
        ty += tag_line

    # Foot index: numbered keywords, the way a magazine lists its contents.
    rest = scene.keywords[1:4]
    foot_y = slab_y + slab_h + layout.px(0.060)
    draw.line([(layout.margin, foot_y), (layout.width - layout.margin, foot_y)],
              fill=(196, 192, 184), width=max(1, layout.px(0.0016)))
    num = load(layout.px(0.017))
    item = load(layout.px(0.019))
    row = foot_y + layout.px(0.024)
    draw.text((layout.margin, row), "01", font=num, fill=palette.accent)
    draw.text((layout.margin + layout.px(0.052), row), scene.on_screen, font=item, fill=(80, 90, 108))
    for index, word in enumerate(rest, start=2):
        row += int(item.size * 1.7)
        draw.text((layout.margin, row), f"{index:02d}", font=num, fill=(160, 166, 180))
        draw.text((layout.margin + layout.px(0.052), row), word, font=item, fill=(112, 122, 140))
    return layer


def _card(layout: Layout, scene, palette: Palette) -> Image.Image:
    """Information card: one point, chips, sized to its own content."""
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    pad = layout.px(0.045)
    width = int(layout.content_width * 0.98)
    font, lines, line_height = fit(scene.on_screen, layout, width - pad * 2, 3, 0.064)
    chip_font = load(layout.px(0.021))
    chips = scene.keywords[:4]
    chip_h = layout.px(0.044)
    height = pad * 2 + layout.px(0.020) + len(lines) * line_height + (
        layout.px(0.034) + chip_h if chips else 0)
    x = (layout.width - width) // 2
    y = int(layout.height * 0.46) - height // 2
    draw.rounded_rectangle([x + layout.px(0.006), y + layout.px(0.012), x + width + layout.px(0.006),
                            y + height + layout.px(0.012)],
                           radius=layout.px(0.028), fill=(228, 224, 214))
    draw.rounded_rectangle([x, y, x + width, y + height], radius=layout.px(0.028),
                           fill=(255, 255, 255))
    circle = layout.px(0.050)
    draw.ellipse([x + pad, y + pad, x + pad + circle, y + pad + circle], fill=palette.accent)
    ty = y + pad + layout.px(0.016)
    for line in lines:
        draw.text((x + pad + circle + layout.px(0.030), ty), line, font=font, fill=palette.ink)
        ty += line_height
    if chips:
        cx = x + pad
        cy = y + height - pad - chip_h
        for label in chips:
            w = measure(chip_font, label) + layout.px(0.030)
            if cx + w > x + width - pad:
                break
            draw.rounded_rectangle([cx, cy, cx + w, cy + chip_h], radius=chip_h // 2,
                                   fill=(243, 240, 233))
            draw.text((cx + layout.px(0.015), cy + layout.px(0.008)), label, font=chip_font,
                      fill=(88, 98, 118))
            cx += w + layout.px(0.016)
    return layer


def _immersive(layout: Layout, scene, palette: Palette, stage: int) -> Image.Image:
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font, lines, line_height = fit(scene.on_screen, layout, layout.content_width, 3, 0.100)
    block = len(lines) * line_height
    y = int(layout.height * 0.44) - block // 2
    for line in lines:
        draw.text((layout.margin, y), line, font=font, fill=palette.paper)
        y += line_height
    keywords = scene.keywords[:4]
    if keywords:
        shown = keywords[max(0, min(stage, len(keywords) - 1))]
        chip = load(layout.px(0.028))
        w = measure(chip, shown) + layout.px(0.046)
        top = y + layout.px(0.036)
        draw.rounded_rectangle([layout.margin, top, layout.margin + w, top + layout.px(0.062)],
                               radius=layout.px(0.031), fill=palette.accent)
        draw.text((layout.margin + layout.px(0.023), top + layout.px(0.012)), shown, font=chip,
                  fill=palette.ink)
        # Remaining keywords stack quietly under the active chip, keeping density high.
        rest = load(layout.px(0.022))
        line = " / ".join(word for word in keywords if word != shown)
        if line:
            draw.text((layout.margin, top + layout.px(0.082)), line, font=rest, fill=(150, 164, 188))
    return layer


def _split(layout: Layout, scene, palette: Palette) -> Image.Image:
    """Comparison frame: solid panel one side, the point on the other."""
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if layout.portrait:
        panel_h = int(layout.height * 0.26)
        panel = [0, int(layout.height * 0.19), layout.width, int(layout.height * 0.19) + panel_h]
        text_x = layout.margin
        text_y = panel[3] + layout.px(0.052)
        max_width = layout.content_width
    else:
        panel_w = int(layout.width * 0.34)
        panel = [0, 0, panel_w, layout.height]
        text_x = panel_w + layout.px(0.05)
        text_y = int(layout.height * 0.32)
        max_width = layout.width - text_x - layout.margin
    draw.rectangle(panel, fill=palette.deep)
    if layout.portrait:
        draw.rectangle([panel[0], panel[3] - layout.px(0.012), panel[2], panel[3]], fill=palette.accent)
    else:
        draw.rectangle([panel[2] - layout.px(0.012), 0, panel[2], panel[1]], fill=palette.accent)
    label = scene.keywords[0] if scene.keywords else "对比"
    lab_font, lab_lines, lab_line = fit(label, layout, (panel[2] - panel[0]) - layout.px(0.09), 3, 0.056)
    ly = (panel[1] + panel[3]) // 2 - (len(lab_lines) * lab_line) // 2
    for line in lab_lines:
        draw.text(((panel[0] + panel[2]) // 2 - measure(lab_font, line) // 2, ly), line,
                  font=lab_font, fill=palette.paper)
        ly += lab_line
    font, lines, line_height = fit(scene.on_screen, layout, max_width, 4, 0.058)
    ty = text_y
    for line in lines:
        draw.text((text_x, ty), line, font=font, fill=palette.ink)
        ty += line_height
    draw.rectangle([text_x, ty + layout.px(0.018), text_x + layout.px(0.10), ty + layout.px(0.025)],
                   fill=palette.accent)
    rest = scene.keywords[1:4]
    if rest:
        note = load(layout.px(0.020))
        yy = ty + layout.px(0.038)
        for word in rest:
            draw.text((text_x, yy), "— " + word, font=note, fill=(122, 132, 150))
            yy += int(note.size * 1.7)
    return layer


def _kinetic(layout: Layout, scene, palette: Palette, stage: int) -> Image.Image:
    """Huge keyword type revealed in speaking order; earlier words recede behind it."""
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    words = (scene.keywords or [scene.on_screen])[:4]
    current = min(max(0, stage), len(words) - 1)
    y = int(layout.height * 0.22)
    for index, word in enumerate(words):
        active = index == current
        size = 0.132 if active else 0.048
        font, lines, line_height = fit(word, layout, layout.content_width, 2, size, minimum=0.72)
        # This style always sits on the dark ground, so the live word must be light.
        color = palette.paper if active else (116, 130, 156)
        for line in lines:
            draw.text((layout.margin, y), line, font=font, fill=color)
            y += line_height
        if active:
            draw.rectangle([layout.margin, y + layout.px(0.010),
                            layout.margin + layout.px(0.13), y + layout.px(0.017)], fill=palette.accent)
            y += layout.px(0.034)
        y += layout.px(0.020)
    return layer


# ------------------------------------------------------------------- assembling


class SceneRenderer:
    """Pre-renders one scene's plates and pastes only small regions per frame."""

    def __init__(self, timeline, scene, index: int, total: int, source_line: str):
        self.layout = Layout(timeline.width, timeline.height)
        self.palette = Palette()
        self.scene = scene
        self.style = scene.layout
        self.dark = self.style in ("immersive", "kinetic")
        self.total_duration = timeline.duration
        self.source_line = source_line
        self.stages = self._stage_times(scene)

        base = background(self.layout, self.style, index, total, self.palette).convert("RGBA")
        header(ImageDraw.Draw(base), self.layout, index + 1, total, self.palette, dark=self.dark)
        self._base = base
        self._plates: dict[int, Image.Image] = {}
        self._complete_cache: dict[tuple[int, str], Image.Image] = {}
        self._captions: dict[str, tuple[Image.Image, int]] = {}
        self._progress = progress_strip(self.layout, self.palette, self.dark)
        self._band_top = self.layout.band_top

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

    def _plate(self, stage: int) -> Image.Image:
        """Full static frame for one keyword stage; computed at most once."""
        cached = self._plates.get(stage)
        if cached is not None:
            return cached
        if self.style == "hook":
            layer = _hook(self.layout, self.scene, self.palette)
        elif self.style == "summary":
            layer = _summary(self.layout, self.scene, self.palette, self.source_line)
        elif self.style == "magazine":
            layer = _magazine(self.layout, self.scene, self.palette)
        elif self.style == "card":
            layer = _card(self.layout, self.scene, self.palette)
        elif self.style == "immersive":
            layer = _immersive(self.layout, self.scene, self.palette, stage)
        elif self.style == "split":
            layer = _split(self.layout, self.scene, self.palette)
        else:
            layer = _kinetic(self.layout, self.scene, self.palette, stage)
        plate = Image.alpha_composite(self._base, layer).convert("RGB")
        self._plates[stage] = plate
        return plate

    def _caption(self, text: str) -> tuple[Image.Image, int]:
        cached = self._captions.get(text)
        if cached is None:
            strip = caption_band(text, self.layout, self.palette, slim=self.dark)
            top = self.layout.height - strip.height
            cached = (strip, top)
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
        key = (stage, text)
        cached = self._complete_cache.get(key)
        if cached is not None:
            return cached
        plate = self._plate(stage)
        if text:
            strip, top = self._caption(text)
            plate = plate.copy()
            plate.paste(strip.convert("RGB"), (0, top), strip)
        self._complete_cache[key] = plate
        return plate

    def frame(self, moment: float) -> Image.Image:
        """Returns a copy of the cached full frame with only the progress row repainted."""
        image = self._complete(self._stage_index(moment), self._caption_at(moment)).copy()
        # Progress: redraw only the thin row instead of compositing the whole frame.
        layout = self.layout
        fraction = moment / max(0.001, self.total_duration)
        row = Image.new("RGBA", (layout.width, self._progress.height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(row)
        y = row.height // 2
        end = layout.margin + (layout.width - layout.margin * 2) * max(0.0, min(1.0, fraction))
        draw.line([(layout.margin, y), (end, y)], fill=(*self.palette.accent, 255),
                  width=max(1, layout.px(0.004)))
        row_top = layout.height - layout.px(0.047)
        image.paste(self._progress.convert("RGB"), (0, row_top), self._progress)
        image.paste(row.convert("RGB"), (0, row_top), row)
        return image