"""Composes frames with Pillow. One layout engine drives both 9:16 and 16:9."""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw

from .fonts import load


@dataclass
class Layout:
    """Derives every measurement from the frame so both aspects stay consistent."""

    width: int
    height: int

    @property
    def portrait(self) -> bool:
        return self.height > self.width

    @property
    def unit(self) -> int:
        """Short edge: keeps type size comparable across 540x960 and 1920x1080."""
        return min(self.width, self.height)

    def px(self, ratio: float) -> int:
        return max(1, int(round(self.unit * ratio)))

    @property
    def margin(self) -> int:
        return self.px(0.059)

    @property
    def content_width(self) -> int:
        """Landscape keeps a readable measure instead of stretching to full width."""
        if self.portrait:
            return self.width - self.margin * 2
        return int(self.width * 0.74)

    @property
    def header_y(self) -> int:
        return self.px(0.089)

    @property
    def rule_y(self) -> int:
        return self.px(0.135)

    @property
    def body_center(self) -> int:
        return int(self.height * (0.45 if self.portrait else 0.53))

    @property
    def caption_bottom(self) -> int:
        return int(self.height * (0.156 if self.portrait else 0.10))


@dataclass
class Palette:
    top: tuple[int, int, int] = (14, 26, 54)
    bottom: tuple[int, int, int] = (32, 58, 96)
    accent: tuple[int, int, int] = (96, 190, 255)
    text: tuple[int, int, int] = (255, 255, 255)
    muted: tuple[int, int, int] = (176, 196, 226)


def wrap(text: str, font, max_width: int, draw: ImageDraw.ImageDraw) -> list[str]:
    """Wraps CJK text by measured width, character by character."""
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


def background(layout: Layout, palette: Palette, scene_index: int, scene_total: int) -> Image.Image:
    """Vertical gradient plus a soft accent glow; tint shifts slightly per scene."""
    image = Image.new("RGB", (layout.width, layout.height), palette.top)
    draw = ImageDraw.Draw(image)
    shift = (scene_index / max(1, scene_total - 1)) if scene_total > 1 else 0.0
    for y in range(layout.height):
        ratio = y / max(1, layout.height - 1)
        color = tuple(
            int(palette.top[i] + (palette.bottom[i] - palette.top[i]) * ratio + (12 if i == 2 else 4) * shift)
            for i in range(3)
        )
        draw.line([(0, y), (layout.width, y)], fill=color)
    glow = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    radius = int(layout.unit * 0.48)
    cx = layout.width - layout.px(0.11)
    cy = int(layout.height * 0.17)
    glow_draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(80, 160, 255, 34))
    composited = Image.alpha_composite(image.convert("RGBA"), glow).convert("RGB")
    return _dither(composited)


_NOISE_CACHE: dict[tuple[int, int], Image.Image] = {}


def _dither(image: Image.Image, strength: int = 3) -> Image.Image:
    """Adds fine grain so 8-bit gradient banding does not survive H.264 encoding.

    Uses PIL's C-level channel maths: one noise plate is cached per frame size and
    added with a -128 offset so it stays centred instead of brightening the frame.
    """
    key = (image.width, image.height)
    noise = _NOISE_CACHE.get(key)
    if noise is None:
        plate = Image.effect_noise(key, strength)
        noise = Image.merge("RGB", (plate, plate, plate))
        _NOISE_CACHE[key] = noise
    return ImageChops.add(image, noise, scale=1.0, offset=-128)


def header(draw: ImageDraw.ImageDraw, layout: Layout, index: int, total: int, palette: Palette) -> None:
    """Template chrome: series tag, scene counter, hairline rule — never model-controlled."""
    draw.text((layout.margin, layout.header_y), "知识速览", font=load(layout.px(0.024)), fill=palette.accent)
    counter = f"{index:02d} / {total:02d}"
    font = load(layout.px(0.022))
    width = draw.textlength(counter, font=font)
    draw.text((layout.width - layout.margin - width, layout.header_y), counter, font=font, fill=palette.muted)
    draw.line(
        [(layout.margin, layout.rule_y), (layout.width - layout.margin, layout.rule_y)],
        fill=(70, 96, 134), width=layout.px(0.002),
    )


def body(scene_layout: str, on_screen: str, labels: list[str], layout: Layout,
         palette: Palette, source_line: str) -> Image.Image:
    """Draws the scene body region; captions and chrome are added by the renderer."""
    image = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    left = layout.margin
    max_width = layout.content_width

    if scene_layout == "hook":
        font = load(layout.px(0.046))
        lines = wrap(on_screen, font, max_width, draw)[:3]
        line_height = layout.px(0.069)
        tagline_font = load(layout.px(0.024))
        block = len(lines) * line_height + layout.px(0.09)
        y = layout.body_center - block // 2
        for line in lines:
            draw.text((left, y), line, font=font, fill=palette.text)
            y += line_height
        draw.rounded_rectangle(
            [left, y + layout.px(0.018), left + layout.px(0.13), y + layout.px(0.024)],
            radius=layout.px(0.003), fill=palette.accent,
        )
        draw.text((left, y + layout.px(0.046)), "先看证据，再下结论", font=tagline_font, fill=palette.muted)

    elif scene_layout == "summary":
        title_font = load(layout.px(0.041))
        line_font = load(layout.px(0.026))
        lines = wrap(source_line, line_font, max_width, draw)[:6]
        line_height = layout.px(0.043)
        block = layout.px(0.086) + len(lines) * line_height + layout.px(0.05)
        y = layout.body_center - block // 2
        draw.text((left, y), "核对来源", font=title_font, fill=palette.text)
        y += layout.px(0.086)
        for line in lines:
            draw.text((left, y), line, font=line_font, fill=palette.muted)
            y += line_height
        draw.rounded_rectangle(
            [left, y + layout.px(0.014), left + layout.px(0.13), y + layout.px(0.020)],
            radius=layout.px(0.003), fill=palette.accent,
        )

    else:
        # The card hugs its content so neither aspect shows a half-empty panel.
        font = load(layout.px(0.037))
        chip_font = load(layout.px(0.024))
        pad_x = layout.px(0.037)
        pad_y = layout.px(0.040)
        line_height = layout.px(0.054)
        chip_height = layout.px(0.048)
        lines = wrap(on_screen, font, max_width - pad_x * 2, draw)[:3]
        has_chips = bool(labels[:4])
        card_height = (
            pad_y * 2 + len(lines) * line_height + (layout.px(0.030) + chip_height if has_chips else 0)
        )
        card_top = layout.body_center - card_height // 2
        draw.rounded_rectangle(
            [left, card_top, left + max_width, card_top + card_height],
            radius=layout.px(0.026), fill=(255, 255, 255, 14), outline=(86, 124, 176, 150),
            width=layout.px(0.002),
        )
        draw.rounded_rectangle(
            [left, card_top + pad_y, left + layout.px(0.007), card_top + card_height - pad_y],
            radius=layout.px(0.004), fill=palette.accent,
        )
        y = card_top + pad_y
        for line in lines:
            draw.text((left + pad_x, y), line, font=font, fill=palette.text)
            y += line_height
        if has_chips:
            x = left + pad_x
            chip_y = y + layout.px(0.030)
            for label in labels[:4]:
                chip_width = draw.textlength(label, font=chip_font)
                if x + chip_width + layout.px(0.031) > left + max_width - pad_x:
                    break
                draw.rounded_rectangle(
                    [x, chip_y, x + chip_width + layout.px(0.031), chip_y + chip_height],
                    radius=layout.px(0.013), outline=(92, 140, 196), width=layout.px(0.002),
                )
                draw.text((x + layout.px(0.016), chip_y + layout.px(0.010)), label,
                          font=chip_font, fill=palette.accent)
                x += chip_width + layout.px(0.046)
    return image


def caption_band(text: str, layout: Layout) -> Image.Image:
    """Builds the transparent caption strip above the bottom safe area."""
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = load(layout.px(0.039))
    max_width = layout.content_width if layout.portrait else int(layout.width * 0.72)
    lines = wrap(text, font, max_width, draw)[:3]
    line_height = layout.px(0.052)
    block_height = len(lines) * line_height + layout.px(0.026)
    top = layout.height - layout.caption_bottom - block_height
    for index, line in enumerate(lines):
        width = draw.textlength(line, font=font)
        x = (layout.width - width) / 2
        y = top + layout.px(0.013) + index * line_height
        draw.rounded_rectangle(
            [x - layout.px(0.017), y - layout.px(0.007),
             x + width + layout.px(0.017), y + line_height - layout.px(0.004)],
            radius=layout.px(0.009), fill=(6, 12, 26, 172),
        )
        draw.text((x, y), line, font=font, fill=(255, 255, 255))
    return layer


def progress(layout: Layout, fraction: float, palette: Palette) -> Image.Image:
    layer = Image.new("RGBA", (layout.width, layout.height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    bar_y = layout.height - layout.px(0.041)
    draw.line(
        [(layout.margin, bar_y), (layout.width - layout.margin, bar_y)],
        fill=(52, 76, 112), width=layout.px(0.005),
    )
    end = layout.margin + (layout.width - layout.margin * 2) * max(0.0, min(1.0, fraction))
    draw.line([(layout.margin, bar_y), (end, bar_y)], fill=palette.accent, width=layout.px(0.005))
    return layer


def compose_frame(scene_layout: str, on_screen: str, labels: list[str], caption: str,
                  layout: Layout, index: int, total: int, fraction: float,
                  source_line: str, palette: Palette) -> Image.Image:
    """One finished frame: background + chrome + body + caption + progress."""
    image = background(layout, palette, index, total).convert("RGBA")
    image = Image.alpha_composite(image, body(scene_layout, on_screen, labels, layout, palette, source_line))
    if caption:
        image = Image.alpha_composite(image, caption_band(caption, layout))
    image = Image.alpha_composite(image, progress(layout, fraction, palette))
    draw = ImageDraw.Draw(image)
    header(draw, layout, index + 1, total, palette)
    return image.convert("RGB")