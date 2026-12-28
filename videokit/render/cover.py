"""Covers: a thumbnail that earns the click without promising anything false.

A knowledge video's cover has one job beyond looking good: it must tell the
viewer, before they click, what the video actually establishes. That rules out
the two easy tricks — a shocked face over a vague claim, or an arrow pointing at
nothing — and leaves an editorial cover with a clear idea.

The cover is derived from the storyboard, so it cannot contain a claim the video
does not make:

* the headline comes from the board title or the hook scene's on-screen text
* the sub-line comes from the closing takeaway
* the kicker names the series, never a topic the script does not cover

Three compositions are produced, and the best one that fits its text is kept:

* **statement** — one large claim, a rule, and the series mark
* **question**  — the hook as a question, with the answer area left empty
* **contrast**  — two labels on either side of a dividing rule

Text is measured with the real font before it is drawn, so a cover never ships
with an ellipsis in the middle of its headline.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from .fonts import load          # noqa: E402
from .palette import ACCENT, DEEP, INK, MIST, PAPER  # noqa: E402

COVER_SIZE = (1280, 720)          # bilibili's recommended 16:9 cover
VERTICAL_SIZE = (1080, 1440)      # 3:4, used by feed and story placements
SAFE = 0.06                       # keep type away from the rounded crop


@dataclass
class Cover:
    path: Path
    style: str
    headline: str
    subline: str
    width: int
    height: int


def _ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def _ground(width: int, height: int, dark: bool) -> Image.Image:
    """A quiet ground with a single soft light, so type sits on contrast."""
    base = Image.new("RGB", (width, height), DEEP if dark else PAPER)
    wash = Image.new("L", (width // 8, height // 8), 0)
    draw = ImageDraw.Draw(wash)
    radius = max(width, height) // 8
    cx, cy = int(width / 8 * 0.74), int(height / 8 * 0.22)
    for step in range(radius, 0, -2):
        alpha = int(26 * (1 - step / radius) ** 1.6)
        draw.ellipse([cx - step, cy - step, cx + step, cy + step], fill=alpha)
    wash = wash.filter(ImageFilter.GaussianBlur(width / 90)).resize((width, height), Image.BICUBIC)
    tint = Image.new("RGB", (width, height), ACCENT if dark else (255, 255, 255))
    return Image.composite(tint, base, wash.point(lambda value: int(value * 1.6)))


def _measure(text: str, font) -> int:
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    return int(probe.textlength(text, font=font))


# Words whose characters must stay on one line. Chinese may break between any two
# characters in theory, but breaking inside these reads as a typo on a cover, where
# the eye lands first and every word is at display size.
GLUED = (
    "数量级", "处理器", "数据中心", "人工智能", "机器学习", "大模型", "小芯片",
    "晶体管", "供应链", "摩尔定律", "算法", "架构", "算力", "显存", "带宽",
    "推理", "训练", "参数", "能效", "良率", "制程", "封装", "生态",
)


def _break_points(text: str) -> list[int]:
    """Indices where a line may legally end.

    After a space, after closing punctuation, or between two characters that no
    glossary word spans. A break inside a glossary word is not offered at all.
    """
    allowed: list[int] = []
    for index in range(1, len(text)):
        left = text[index - 1]
        if left == " " or left in "，。！？；：、,.;:!?）)」』”：":
            allowed.append(index)
            continue
        if not _inside_glued(text, index):
            allowed.append(index)
    return [i for i in allowed if text[i] not in "，。！？；：、,.;:!?）)」』”" and not (text[i-1].isascii() and text[i].isascii() and not text[i-1].isspace() and not text[i].isspace())] + [len(text)]


def _inside_glued(text: str, index: int) -> bool:
    """Whether `text[index]` sits inside a word that must not be split.

    Checked by looking backwards from the position for a glued word that would
    still be open here. Scanning forwards with `find` examined every occurrence and
    blocked far too much, which is what produced one character per line.
    """
    for word in GLUED:
        for start in range(max(0, index - len(word) + 1), index):
            if text.startswith(word, start) and start < index < start + len(word):
                return True
    return False


def _greedy(text: str, font, width: int, allowed: list[int]) -> list[str]:
    """Fills each line as far as the legal break points allow.

    When even one glued word is wider than the box, that word is placed alone on
    its own line rather than split character by character. A word broken mid-way
    reads as a typo; a word on its own line reads as a design choice, and the
    caller's size search will normally have shrunk the type before this happens.
    """
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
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
            # No legal break fits. Take the smallest glued unit that starts here,
            # so the word moves to the next line whole.
            unit = next((pt - start for pt in allowed if pt > start), len(text) - start)
            best = start + max(1, unit)
        lines.append(text[start:best].strip())
        start = best
    return [line for line in lines if line]


def _glued_unit(text: str, start: int) -> int:
    """Length of the shortest glued word beginning at `start`, or 1."""
    for word in GLUED:
        if text.startswith(word, start):
            return len(word)
    return 1


def _wrap(text: str, font, width: int) -> list[str]:
    """Breaks at legal points and evens the lines out.

    Greedy alone leaves the last line carrying one character — 算力便宜了两个 / 数 /
    量 / 级 — which reads worse than a deliberate two-line break. The narrowest box
    that still yields the same number of lines gives an even rag.
    """
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    text = text.strip()
    if not text:
        return []
    if probe.textlength(text, font=font) <= width:
        return [text]
    allowed = _break_points(text)
    widest = _greedy(text, font, width, allowed)
    if len(widest) <= 1:
        return widest
    # Binary search the narrowest measure that keeps the same line count.
    low, high = 1, width
    best = widest
    while low <= high:
        middle = (low + high) // 2
        candidate = _greedy(text, font, middle, allowed)
        if len(candidate) <= len(widest):
            best = candidate
            high = middle - 1
        else:
            low = middle + 1
    return best


def _fit(text: str, width: int, height: int, start: int, minimum: int,
         weight: str = "bold", max_lines: int = 3) -> tuple[object, list[str], int]:
    """The largest face at which the whole headline fits, without losing a character.

    A word-aware wrap can produce a very short last line (a lone 级 at the end of
    数量级). That is legal, and shrinking the type is the correct answer: a cover
    that drops the end of its own headline is worse than one set a size smaller.
    """
    size = start
    fallback = None
    while size >= 10:
        font = load(size, weight)
        lines = _wrap(text, font, width)
        lead = int(size * 1.18)
        if (len(lines) <= max_lines and len(lines) * lead <= height
                and all(_measure(line, font) <= width for line in lines)
                and "".join("".join(lines).split()) == "".join(text.split())):
            if len(lines) == 1 or len(lines[-1].strip()) > 1:
                return font, lines, lead
            if fallback is None:
                fallback = (font, lines, lead)
            if size < minimum and fallback:
                break
        size = min(size - 1, int(size * 0.95))
    if fallback:
        return fallback
    raise ValueError("cover headline cannot fit without truncation")


def _ink_top(font, reference: str = "国") -> int:
    return font.getbbox(reference)[1]


def _draw_lines(draw: ImageDraw.ImageDraw, font, lines: list[str], x: int, y: int,
                fill, line_height: int) -> int:
    top = _ink_top(font)
    for index, line in enumerate(lines):
        draw.text((x, y + index * line_height - top), line, font=font, fill=fill)
    return y + len(lines) * line_height


def _statement(width: int, height: int, kicker: str, headline: str, subline: str,
               dark: bool) -> Image.Image:
    image = _ground(width, height, dark)
    draw = ImageDraw.Draw(image)
    ink = PAPER if dark else INK
    muted = MIST if dark else (104, 114, 134)
    pad = int(width * SAFE)

    mark = max(10, width // 150)
    draw.rectangle([pad, pad + mark // 2, pad + mark * 2, pad + mark * 2], fill=ACCENT)
    label = load(max(18, width // 54), "bold")
    draw.text((pad + mark * 3, pad), kicker, font=label, fill=muted)

    head_box = int(width * 0.74)
    font, lines, line_height = _fit(headline, head_box, int(height * 0.46),
                                   max(40, width // 15), max(28, width // 28), max_lines=3)
    body = load(max(20, width // 46), "regular") if subline else None
    body_lines = _wrap(subline, body, int(width * 0.66))[:2] if body else []
    body_lead = int(body.size * 1.35) if body else 0

    # Stack the block, then centre it optically in the safe area. A cover whose text
    # hugs the top edge reads as a slide, not as a poster.
    rule_h = max(4, height // 110)
    gap_rule = int(height * 0.045)
    gap_body = int(height * 0.06)
    block = len(lines) * line_height + gap_rule + rule_h
    if body_lines:
        block += gap_body + len(body_lines) * body_lead
    top_pad = pad + int(height * 0.10)
    available = height - top_pad - pad - int(height * 0.05)
    y = top_pad + max(0, (available - block) // 2)

    y = _draw_lines(draw, font, lines, pad, y, ink, line_height)
    rule_y = y + gap_rule
    draw.rectangle([pad, rule_y, pad + int(width * 0.12), rule_y + rule_h], fill=ACCENT)
    if body_lines:
        _draw_lines(draw, body, body_lines, pad, rule_y + rule_h + gap_body, muted, body_lead)
    return image


def _question(width: int, height: int, kicker: str, headline: str, subline: str,
              dark: bool) -> Image.Image:
    image = _ground(width, height, dark)
    draw = ImageDraw.Draw(image)
    ink = PAPER if dark else INK
    muted = MIST if dark else (104, 114, 134)
    pad = int(width * SAFE)

    label = load(max(18, width // 52), "bold")
    draw.text((pad, pad), kicker, font=label, fill=muted)

    text = headline if headline.endswith(("？", "?")) else f"{headline}？"
    font, lines, line_height = _fit(text, int(width * 0.82), int(height * 0.56),
                                   max(44, width // 14), max(30, width // 26), max_lines=3)
    body = load(max(20, width // 48), "regular") if subline else None
    body_lines = _wrap(subline, body, int(width * 0.70))[:2] if body else []
    body_lead = int(body.size * 1.35) if body else 0
    rule_h = max(4, height // 130)
    gap_rule = int(height * 0.07)
    gap_body = int(height * 0.05)
    block = len(lines) * line_height + gap_rule + rule_h
    if body_lines:
        block += gap_body + len(body_lines) * body_lead
    y = pad + int(height * 0.10) + max(0, (height - pad * 2 - int(height * 0.15) - block) // 2)
    y = _draw_lines(draw, font, lines, pad, y, ink, line_height)

    # An empty band below the question: the answer is what the video is for.
    band_y = y + gap_rule
    draw.rectangle([pad, band_y, width - pad, band_y + rule_h], fill=ACCENT)
    if body_lines:
        _draw_lines(draw, body, body_lines, pad, band_y + rule_h + gap_body, muted, body_lead)
    return image


def _contrast(width: int, height: int, kicker: str, headline: str, subline: str,
              dark: bool) -> Image.Image:
    """Two halves: the left carries the claim, the right carries the consequence."""
    image = _ground(width, height, dark)
    draw = ImageDraw.Draw(image)
    ink = PAPER if dark else INK
    muted = MIST if dark else (104, 114, 134)
    pad = int(width * SAFE)
    half = width // 2

    draw.rectangle([half - 1, int(height * 0.12), half + 1, int(height * 0.86)],
                   fill=(255, 255, 255, 40) if dark else (206, 200, 188))

    label = load(max(18, width // 54), "bold")
    draw.text((pad, pad), kicker, font=label, fill=muted)

    # Left: the claim, wrapped narrow.
    font, lines, line_height = _fit(headline, half - pad * 2 - int(width * 0.02),
                                   int(height * 0.52), max(38, width // 16),
                                   max(26, width // 34), max_lines=4)
    _draw_lines(draw, font, lines, pad, int(height * 0.26), ink, line_height)

    if subline:
        parts = [part.strip() for part in subline.replace("；", "、").split("、") if part.strip()]
        first = parts[0] if parts else subline
        second = parts[1] if len(parts) > 1 else ""
        # The right column is narrower than the left one; type must be sized to it,
        # not to the frame, or a single word ends up alone on a line.
        right_box = width - half - pad * 2
        body, first_lines, first_lead = _fit(first, right_box, int(height * 0.34),
                                             max(22, width // 50), max(15, width // 82),
                                             weight="bold", max_lines=3)
        x = half + pad
        # Centre the right column vertically against the left headline block.
        left_block = len(lines) * line_height
        right_block = len(first_lines) * first_lead
        y = int(height * 0.30) + max(0, (left_block - right_block) // 2 - int(height * 0.02))
        y = _draw_lines(draw, body, first_lines, x, y, ACCENT, first_lead)
        if second:
            quiet, second_lines, quiet_lead = _fit(second, right_box, int(height * 0.22),
                                                  max(18, width // 62), max(14, width // 95),
                                                  weight="regular", max_lines=3)
            _draw_lines(draw, quiet, second_lines, x, y + int(height * 0.05), muted, quiet_lead)
    return image


def _photo_cover(width: int, height: int, kicker: str, headline: str, subline: str,
                 dark: bool, hero) -> Image.Image:
    """A photographic cover: the real subject full bleed, the claim set on a scrim.

    A cover that shows the thing the video is about outperforms one that only sets a
    claim, and it cannot promise anything the cut does not show: the picture is the
    one used in the video itself.
    """
    from .photo import PhotoLayer, load_source, vertical_mask

    source = load_source(Path(hero)) if not isinstance(hero, Image.Image) else hero
    layer = PhotoLayer(source, (width, height), focus=(0.5, 0.42), zoom_from=1.0, zoom_to=1.0)
    image = layer.still((width, height), zoom=1.02).convert("RGB")
    shade = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = vertical_mask(width, height, 0.30, 1.0, 0, 236, gamma=1.5)
    shade.paste((6, 9, 17, 255), (0, 0), mask)
    top = vertical_mask(width, height, 0.0, 0.22, 120, 0, gamma=1.3)
    shade.paste((6, 9, 17, 255), (0, 0), top)
    image = Image.alpha_composite(image.convert("RGBA"), shade).convert("RGB")
    draw = ImageDraw.Draw(image)
    pad = int(width * SAFE)

    label = load(max(18, width // 56), "bold")
    draw.text((pad, pad), kicker, font=label, fill=(240, 236, 228))

    head_box = int(width * 0.80)
    font, lines, line_height = _fit(headline, head_box, int(height * 0.40),
                                   max(42, width // 15), max(30, width // 30), max_lines=3)
    sub_font = load(max(20, width // 48), "regular") if subline else None
    sub_lines = _wrap(subline, sub_font, int(width * 0.70))[:2] if sub_font else []
    sub_lead = int(sub_font.size * 1.4) if sub_font else 0
    rule_h = max(4, height // 120)
    gap_rule = int(height * 0.045)
    gap_sub = int(height * 0.05)
    block = len(lines) * line_height + gap_rule + rule_h + (gap_sub + len(sub_lines) * sub_lead if sub_lines else 0)
    bottom = height - int(height * 0.10)
    y = bottom - block
    y = _draw_lines(draw, font, lines, pad, y, (255, 255, 255), line_height)
    draw.rectangle([pad, y + gap_rule, pad + int(width * 0.12), y + gap_rule + rule_h], fill=ACCENT)
    if sub_lines:
        _draw_lines(draw, sub_font, sub_lines, pad, y + gap_rule + rule_h + gap_sub,
                    (226, 231, 240), sub_lead)
    return image


STYLES = {"statement": _statement, "question": _question, "contrast": _contrast,
          "photo": _photo_cover}


def _wide_art(style, width, height, title, subline, hero):
    from .grid import Grid
    from .layouts import (ACCENT, CREAM, INK, INK_SOFT, MIST, NIGHT, OCHRE, PAPER, RULE, RULE_DARK, SEA,
                          block, _accent_bar, _rule)
    from .photo import PhotoLayer, load_source, horizontal_mask, vertical_mask
    grid = Grid.of(width, height)
    u = grid.unit
    if style == 'photo':
        src = load_source(hero)
        image = PhotoLayer(src, (width, height)).still((width, height))
        # Dark falloff on the left third for the title, and at the bottom for context.
        shade = Image.new('RGBA', (width, height), (10, 18, 26, 255))
        mask = horizontal_mask(width, height, .08, .66, 224, 0, gamma=1.2)
        shade.putalpha(mask)
        image = Image.alpha_composite(image.convert('RGBA'), shade).convert('RGB')
        d = ImageDraw.Draw(image)
        from .photo import vertical_mask as _vm
        scrim = Image.new('RGBA', (width, height), (10, 18, 26, 255))
        scrim.putalpha(_vm(width, height, .70, .98, 0, 150))
        image = Image.alpha_composite(image.convert('RGBA'), scrim).convert('RGB')
        d = ImageDraw.Draw(image)
        _accent_bar(d, grid, .068, .118, .056, OCHRE)
        block(d, grid, title, (.068, .175, .50, .48), .122, CREAM, family='serif', rows=3, leading=1.2)
        if subline and subline != title:
            block(d, grid, subline, (.068, .70, .56, .14), .037, (232, 236, 236), family='sans',
                  weight='regular', rows=2)
    elif style == 'statement':
        image = Image.new('RGB', (width, height), NIGHT)
        d = ImageDraw.Draw(image)
        _rule(d, grid, .068, .09, .932, .09, RULE_DARK, thick=.0015)
        _accent_bar(d, grid, .068, .15, .068, OCHRE)
        block(d, grid, title, (.068, .20, .80, .46), .128, CREAM, family='serif', rows=3, leading=1.2)
        if subline and subline != title:
            block(d, grid, subline, (.068, .70, .78, .13), .038, MIST, family='sans', weight='regular', rows=2)
    else:
        night = style == 'question'
        image = Image.new('RGB', (width, height), SEA if night else PAPER)
        d = ImageDraw.Draw(image)
        ink = CREAM if night else INK
        accent = OCHRE if night else ACCENT
        _accent_bar(d, grid, .068, .13, .064, accent)
        block(d, grid, title, (.068, .18, .84, .40), .118, ink, family='serif', rows=3, leading=1.2)
        _rule(d, grid, .068, .635, .932, .635, RULE_DARK if night else RULE, thick=.0016)
        if subline and subline != title:
            block(d, grid, subline, (.068, .665, .84, .15), .046, MIST if night else INK_SOFT,
                  family='serif', weight='regular', rows=2)
    return image


def make_covers(title: str, headline: str, subline: str, out_dir: Path, *,
                kicker: str = "知识速览", aspect: str = "16x9",
                hero: Path | None = None,
                styles: tuple[str, ...] = ("statement", "question", "contrast")) -> list[Cover]:
    """Renders every requested composition and returns the files written.

    `headline` and `subline` come from the storyboard, so a cover can only claim
    what the video itself establishes. When a photo scene exists, a photographic
    cover is produced first: the subject the cut actually shows, with the claim.
    """
    width, height = COVER_SIZE if aspect == "16x9" else VERTICAL_SIZE
    out_dir.mkdir(parents=True, exist_ok=True)
    covers: list[Cover] = []
    order = list(styles)
    if hero is not None and Path(hero).is_file():
        order = [*order, "photo"]
    for style in order:
        painter = STYLES.get(style)
        if painter is None:
            continue
        if style == "photo" and hero is None:
            continue
        if aspect == "16x9":
            image = _wide_art(style,width,height,headline or title,subline,hero)
        elif style == "photo":
            image = _photo_cover(width, height, kicker, headline or title, subline, True, hero)
        else:
            image = painter(width, height, kicker, headline or title, subline, dark=style != "contrast")
        # `contrast` reads on paper; the others read on the deep ground.
        path = out_dir / f"cover_{aspect}_{style}.png"
        image.save(path, "PNG", optimize=True)
        covers.append(Cover(path=path, style=style, headline=headline or title,
                            subline=subline, width=width, height=height))
    return covers


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="videokit.cover")
    parser.add_argument("--title", required=True)
    parser.add_argument("--headline", default="")
    parser.add_argument("--subline", default="")
    parser.add_argument("--kicker", default="知识速览")
    parser.add_argument("--aspect", default="16x9", choices=["16x9", "3x4"])
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    covers = make_covers(args.title, args.headline, args.subline, Path(args.out),
                         kicker=args.kicker, aspect=args.aspect)
    for cover in covers:
        print(cover.path)
    return 0 if covers else 1


if __name__ == "__main__":
    raise SystemExit(main())