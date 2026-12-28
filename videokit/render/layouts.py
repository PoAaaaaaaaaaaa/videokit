"""Editorial plates: printed-magazine typography, hairlines and deliberate whitespace.

Design rules for the 16:9 cut:
- One consistent 8% outer margin; no floating cards, pills, badges or progress bars.
- Display type is Noto Serif CJK SC (falls back to Sans Bold automatically);
  supporting labels and captions use Noto Sans CJK SC.
- Nothing is drawn that does not carry meaning: only short rules, hairlines and type.
"""
from __future__ import annotations

import re
from functools import partial

from PIL import Image, ImageDraw

from .fonts import load as _font
from .grid import Grid

PAPER = '#f3efe6'
PAPER_DEEP = '#e8e2d5'
INK = '#16232e'
INK_SOFT = '#5a6772'
SEA = '#173f3d'
NIGHT = '#14212d'
ACCENT = '#b23a24'
OCHRE = '#d99b43'
CREAM = '#f6f2e9'
MIST = '#b8c4c6'
RULE = '#d4ccbd'
RULE_DARK = '#355256'
WHITE = '#ffffff'
# Back-compat aliases used by cover.py / photolayouts.py
ORANGE = ACCENT
SUN = OCHRE

GLUED = (
    "藏在", "哪儿", "哪里", "为什么", "怎么", "什么", "多少", "可以", "不是", "地球", "月球",
    "照片", "时候", "问题", "地方", "东西", "他们", "我们", "你们", "自己", "没有", "因为",
    "所以", "但是", "如果", "已经", "还是", "就是", "这个", "那个", "这些", "那些", "后面",
    "前面", "里面", "外面", "上面", "下面", "旁边", "中间", "看见", "找到", "发给", "传到",
    "变成", "打开", "连接", "手机", "电脑", "屏幕", "文件", "数据", "网络", "相机", "镜头",
    "照片", "颜色", "白色", "蓝色", "冰川", "海岸", "宇航员", "飞船", "卫星", "月亮", "太阳",
    "数量级", "处理器", "数据中心", "人工智能", "机器学习", "大模型", "小芯片", "晶体管",
    "供应链", "摩尔定律", "算法", "架构", "算力", "显存", "带宽", "推理", "训练", "参数",
    "能效", "良率", "制程", "封装", "生态", "开源", "编码", "解码", "延迟", "分辨率",
)
NO_LINE_START = set("，。！？；：、,.;:!?）)」』”’%")
NO_LINE_END = set("（(「『“‘")
LATIN_RUN = re.compile(r"[A-Za-z0-9]")


def _inside_latin(text: str, index: int) -> bool:
    left = text[index - 1] if index > 0 else ""
    right = text[index] if index < len(text) else ""
    return bool(LATIN_RUN.match(left) and LATIN_RUN.match(right))


def inside_glued(text: str, index: int) -> bool:
    for word in GLUED:
        for start in range(max(0, index - len(word) + 1), index):
            if text.startswith(word, start) and start < index < start + len(word):
                return True
    return False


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


def typeset(text, width, height, size, rows=2, weight='bold', *, verbatim=False, family='serif', leading=1.26):
    """Fit whole phrases by measured glyph bounds, never truncate an overlong token."""
    text = str(text) if verbatim else ' '.join(str(text).split())
    if not text.strip():
        return None, [], 0
    protected = set()
    for m in re.finditer(r'[A-Za-z0-9]+(?:[.+/_-][A-Za-z0-9]+)*(?:\s+\d{2,5}[A-Za-z]*|\s?(?:秒钟|秒|分钟|小时|公里|纳米|亿|万|年|倍|张|次|%|％|GB|TB|MHz|GHz))?', text):
        protected.update(range(m.start() + 1, m.end()))
    points = [0] + [p for p in break_points(text) if p not in protected] + [len(text)]

    def attempt(px):
        font = _font(px, weight, family)
        lead = round(px * leading)
        capacity = min(rows, int(height // max(1, lead)))
        if capacity < 1 or font.getlength(text) > capacity * width + px * .2:
            return None
        if font.getlength(text) <= width:
            lines = [text]
        else:
            prev = {0: (0, [])}
            for _ in range(capacity):
                nxt = {}
                for i, (score, ls) in prev.items():
                    for j in points:
                        if j <= i:
                            continue
                        part = text[i:j] if verbatim else text[i:j].strip()
                        if not part.strip():
                            continue
                        w = font.getlength(part)
                        if w > width:
                            break
                        cost = score + (1 - w / width) ** 2 + (1.2 if len(part.strip()) == 1 else 0)
                        # Prefer breaking at punctuation and balancing line lengths.
                        if part[-1] in '，。！：？,、': cost -= .35
                        if part[-1] in '，、' and j == len(text): cost += .4
                        if j not in nxt or cost < nxt[j][0]:
                            nxt[j] = (cost, ls + [part])
                if len(text) in nxt:
                    lines = nxt[len(text)][1]
                    break
                prev = nxt
            else:
                return None
        if any((b := font.getbbox(s))[2] - b[0] > width or b[3] - b[1] > lead for s in lines):
            return None
        return font, lines, lead

    lo, hi, best = 1, max(1, int(size)), None
    while lo <= hi:
        px = (lo + hi) // 2
        result = attempt(px)
        if result:
            best = result
            lo = px + 1
        else:
            hi = px - 1
    if not best:
        raise ValueError('text cannot fit inside safe area')
    return best


def _segments(line: str, accents):
    """Split a line into (piece, is_accent) without altering a single character."""
    spans = []
    for word in accents or ():
        word = str(word).strip()
        if not word:
            continue
        start = 0
        while True:
            pos = line.find(word, start)
            if pos < 0:
                break
            spans.append((pos, pos + len(word)))
            start = pos + len(word)
    if not spans:
        return [(line, False)]
    spans.sort()
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    out, cur = [], 0
    for a, b in merged:
        if a > cur:
            out.append((line[cur:a], False))
        out.append((line[a:b], True))
        cur = b
    if cur < len(line):
        out.append((line[cur:], False))
    return [(p, k) for p, k in out if p]


def lettering(draw, text, box, size, ink, *, rows=2, weight='bold', align='left', stroke=0,
              verbatim=False, family='serif', accents=(), accent_ink=None, leading=1.26):
    x, y, w, h = box
    font, lines, lead = typeset(text, w - 2 * stroke, h - 2 * stroke, size, rows, weight,
                                verbatim=verbatim, family=family, leading=leading)
    top = y + (h - (len(lines) - 1) * lead - (font.getbbox('国Ag')[3] - font.getbbox('国Ag')[1])) / 2
    # Simpler, exact per-line optical centering inside the lead slot:
    slot_top = y + max(0, (h - len(lines) * lead) / 2)
    for i, line in enumerate(lines):
        bbox = font.getbbox(line)
        lw, lh = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if align == 'center':
            left = x + stroke + (w - 2 * stroke - lw) / 2 - bbox[0]
        elif align == 'right':
            left = x + stroke + (w - 2 * stroke) - lw - bbox[0]
        else:
            left = x + stroke - bbox[0]
        baseline_y = slot_top + i * lead + (lead - lh) / 2 - bbox[1]
        if accents and accent_ink is not None:
            cx = left
            for piece, hit in _segments(line, accents):
                draw.text((round(cx), round(baseline_y)), piece, font=font,
                          fill=accent_ink if hit else ink, stroke_width=stroke, stroke_fill='#0a121a')
                cx += draw.textlength(piece, font=font)
        else:
            draw.text((round(left), round(baseline_y)), line, font=font, fill=ink,
                      stroke_width=stroke, stroke_fill='#0a121a')
    return lines


def block(draw, grid, text, box, scale, ink=INK, **kwargs):
    x, y, w, h = box
    return lettering(draw, text, (round(x * grid.width), round(y * grid.height),
                                  round(w * grid.width), round(h * grid.height)),
                     scale * grid.unit, ink, **kwargs)


def _rule(d, grid, x0, y0, x1, y1, color, thick=0.0022):
    d.line((x0 * grid.width, y0 * grid.height, x1 * grid.width, y1 * grid.height),
           fill=color, width=max(1, round(grid.unit * thick)))


def _accent_bar(d, grid, x, y, w, color):
    d.rectangle((round(x * grid.width), round(y * grid.height),
                 round((x + w) * grid.width), round((y + 0.0085) * grid.height)), fill=color)


def _focus_keyword(text: str, words: list[str]) -> list[str]:
    return [w for w in words if w and w in text][:1]


# Use identical unit boundaries for parsing and scaling. Match long units first.
_STAT_UNIT = (r'(?:年\s*\d+\s*月(?:\s*\d+\s*[日号])?|月\s*\d+\s*[日号]|'
              r'万元|亿元|美元|毫秒|分钟|小时|公里|纳米|毫米|GHz|MHz|GB|MB|TB|ms|km|nm|'
              r'[%％倍万亿元秒天张次核年月日号])')
_STAT_FIGURE = re.compile(
    r'(?P<number>(?:不到|超过|约|至少|最多|仅|近)?[+\u2212-]?\d+(?:,\d{3})*(?:\.\d+)?'
    r'(?:[\u2013~至-]\d+(?:\.\d+)?)?)(?:\s*(?P<unit>' + _STAT_UNIT + r'))?', re.I)


def plate(name, grid, scene, *, index, total, dark=False, sources='', stage=-1):
    text = scene.on_screen
    words = [str(k).strip() for k in scene.keywords[:4] if str(k).strip()]
    u = grid.unit

    if name in ('cover', 'closing'):
        # Opening in deep cinema blue-green; closing returns to warm paper — a clean arc.
        night = name == 'cover'
        bg = NIGHT if night else PAPER
        ink = CREAM if night else INK
        accent = OCHRE if night else ACCENT
        muted = MIST if night else INK_SOFT
        img = Image.new('RGB', (grid.width, grid.height), bg)
        d = ImageDraw.Draw(img)
        _rule(d, grid, .08, .095, .92, .095, RULE_DARK if night else RULE, thick=.0014)
        _accent_bar(d, grid, .08, .172, .072, accent)
        block(d, grid, text, (.08, .225, .80, .40), .118, ink, rows=3, family='serif', leading=1.24)
        if sources:
            clean_source = sources if len(sources) <= 46 else sources[:46]
            block(d, grid, clean_source, (.08, .682, .80, .07), .024, muted, family='sans',
                  weight='regular', rows=2)
        return img

    # Ground rhythm: statements alternate deep pine and warm paper by position so a
    # run of pure-type scenes breathes like alternating recto/verso pages.
    night = dark or (name == 'statement' and index % 2 == 0)
    if name in ('stat', 'contrast', 'list', 'quote'):
        night = False

    bg = SEA if night else PAPER
    ink = CREAM if night else INK
    soft = MIST if night else INK_SOFT
    accent = OCHRE if night else ACCENT
    img = Image.new('RGB', (grid.width, grid.height), bg)
    d = ImageDraw.Draw(img)

    if name == 'stat':
        # Accept "1972 年 12 月", "3.5 倍", "35%", "不到 2 纳米", "68% 的人" etc.
        m = _STAT_FIGURE.search(text)
        if m and not re.search(r'[0-9A-Za-z]', text[:m.start()] + text[m.end():]):
            before, figure, after = text[:m.start()].strip(), m.group().strip(), text[m.end():].strip()
            _rule(d, grid, .08, .125, .92, .125, RULE, thick=.0016)
            if before:
                block(d, grid, before, (.08, .17, .84, .105), .052, INK_SOFT, family='sans',
                      weight='regular', rows=1)
            if m.group('unit'):
                num, unit = m.group('number'), m.group('unit')
                max_num_px = round(u * .26)
                fn = _font(max_num_px, 'bold', 'serif')
                fu = _font(round(u * .078), 'bold', 'serif')
                nw, uw = fn.getlength(num), fu.getlength(unit)
                gap = .022 * grid.width
                fit = min(1.0, (.80 * grid.width) / max(1.0, nw + gap + uw))
                fn = _font(round(max_num_px * fit), 'bold', 'serif')
                fu = _font(round(u * .078 * fit), 'bold', 'serif')
                nw = fn.getlength(num)
                total_w = nw + gap + fu.getlength(unit)
                nx = .5 * grid.width - total_w / 2
                top = round(.32 * grid.height)
                # Align the visible ink, not font ascenders (CJK and figures have different metrics).
                nb = fn.getbbox(num)
                num_y = top - nb[1]
                unit_y = num_y + nb[3] - fu.getbbox(unit)[3]
                d.text((round(nx), round(num_y)), num, font=fn, fill=ACCENT)
                d.text((round(nx + nw + gap), round(unit_y)), unit, font=fu, fill=INK)
            else:
                block(d, grid, figure, (.06, .28, .88, .34), .21, ACCENT, family='serif', rows=1, align='center', leading=1.1)
            if after:
                block(d, grid, after, (.14, .635, .72, .12), .05, INK, family='serif', weight='regular', align='center', rows=2)
            _rule(d, grid, .08, .79, .92, .79, RULE, thick=.0016)
            return img

    if name == 'contrast' and len(words) >= 2:
        _accent_bar(d, grid, .08, .118, .052, ACCENT)
        block(d, grid, text, (.08, .16, .84, .13), .062, INK_SOFT, family='sans', weight='bold', rows=1)
        _rule(d, grid, .5, .345, .5, .71, RULE, thick=.0018)
        for i, word in enumerate(words[:2]):
            active = (stage == i)
            dimmed = stage >= 0 and not active
            col = ACCENT if active else (INK_SOFT if dimmed else INK)
            x = .08 if i == 0 else .555
            block(d, grid, word, (x, .36, .365, .31), .098, col, family='serif', rows=2, leading=1.2)
            if active:
                _accent_bar(d, grid, x, .70, .055, ACCENT)
        return img

    if name == 'list' and len(words) >= 2:
        items = words[:4]
        _accent_bar(d, grid, .08, .128, .06, ACCENT)
        block(d, grid, text, (.08, .18, .32, .48), .083, INK, family='serif', rows=3, leading=1.24)
        top, bottom = .135, .755
        step = (bottom - top) / len(items)
        for i, word in enumerate(items):
            y = top + i * step
            active = (stage == i)
            dimmed = stage >= 0 and not active
            col = ACCENT if active else (INK_SOFT if dimmed else INK)
            block(d, grid, f'{i + 1:02d}', (.465, y + step * .18, .07, step * .6), .034,
                  ACCENT if active else INK_SOFT, family='sans', weight='regular', rows=1)
            block(d, grid, word, (.555, y + step * .08, .365, step * .78), min(.066, step * .54),
                  col, family='serif', rows=1, leading=1.1)
            _rule(d, grid, .465, y + step, .92, y + step, RULE, thick=.0013)
        return img

    if name == 'quote':
        # Quiet, centered literary quotation on warm paper — deliberately different.
        block(d, grid, '“', (.08, .14, .16, .18), .13, ACCENT, family='serif', rows=1)
        block(d, grid, text, (.14, .245, .72, .37), .074, INK, family='serif',
              weight='regular', rows=3, leading=1.44, align='center')
        _rule(d, grid, .44, .675, .56, .675, '#c9c0b2', thick=.002)
        return img

    # Statement: two distinct editorial compositions on alternating grounds.
    # - Deep pine ground: large left-aligned serif statement with a short amber bar.
    # - Warm paper ground: statement set lower-left over generous top margin, with a
    #   single short hairline above it (never the same red tick every time).
    if night:
        _accent_bar(d, grid, .08, .205, .068, accent)
        block(d, grid, text, (.08, .258, .82, .41), .112, ink, family='serif', rows=3, leading=1.24,
              accents=_focus_keyword(text, words), accent_ink=accent)
    else:
        _rule(d, grid, .08, .225, .20, .225, ACCENT, thick=.004)
        block(d, grid, text, (.08, .265, .82, .40), .108, ink, family='serif', rows=3, leading=1.24,
              accents=_focus_keyword(text, words), accent_ink=accent)
    return img


def _stat_tokens(text: str) -> tuple[str, str, str] | None:
    """Splits a headline into figure, unit and the words that frame it."""
    raw = " ".join(str(text or "").split())
    match = re.search(r"([0-9]+(?:[.,][0-9]+)?)(\s*)(%|％|倍|纳米|微米|毫米|公里|千米|米|kg|GB|TB|MB|kW|W|V|A|MHz|GHz|nm|mm|ms|s|x|×)?", raw)
    if not match:
        return None
    number = match.group(1)
    unit = (match.group(3) or "").strip()
    before = raw[:match.start()].strip()
    after = raw[match.end():].strip()
    tail = (before + (" " if before and after else "") + after).strip(" ，,。")
    tail = re.sub(r"^[的的是为占达约有]", "", tail).strip()
    if not tail and not unit:
        return None
    return number, unit, tail


LAYOUTS = {name: partial(plate, name) for name in ('statement', 'stat', 'contrast', 'list', 'quote', 'cover', 'closing')}

PHOTO_LAYOUTS = ("photo_full", "photo_split", "photo_plate")

# Legacy names remain accepted, mapping to the job they actually do.
ALIASES = {
    "hook": "cover",
    "summary": "closing",
    "magazine": "statement",
    "card": "statement",
    "immersive": "statement",
    "split": "contrast",
    "kinetic": "statement",
    "echo": "statement",
    "banner": "statement",
    "chapter": "statement",
    "press": "list",
    "glow": "list",
}


def resolve(layout: str) -> str:
    name = (layout or "statement").strip().lower()
    if name in LAYOUTS or name in PHOTO_LAYOUTS:
        return name
    return ALIASES.get(name, "statement")
