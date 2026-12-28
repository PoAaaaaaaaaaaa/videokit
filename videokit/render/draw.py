"""Cached editorial plates and independent, verbatim caption layers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import layouts, photolayouts
from .fonts import load
from .grid import Grid
from .photo import PhotoError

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


class Layout:
    """Short-edge proportions shared by caption planning and painting."""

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



def caption_band(text: str, layout: Layout, palette: Palette, slim=False, *, paper=False) -> Image.Image:
    """Crisp bold subtitles: clean ivory glyphs with a tight dark outline.

    No blurred rectangle and no grey band — only pixels belonging to the glyphs
    have non-zero alpha, so paper margins stay spotless.
    """
    w, h = layout.width, layout.height
    bh = round(h * .185)
    box = (round(w * .07), round(bh * .08), round(w * .86), round(bh * .72))
    # Tight outline only (stroke_fill '#0a121a'), then solid ivory fill.
    outline = Image.new('RGBA', (w, bh), (0, 0, 0, 0))
    lines = layouts.lettering(ImageDraw.Draw(outline), text, box, layout.pt(.053), '#f8f5ec',
                              rows=2, align='center', weight='bold', family='sans',
                              stroke=max(2, layout.px(.0032)), verbatim=True, leading=1.2)
    fill = Image.new('RGBA', (w, bh), (0, 0, 0, 0))
    layouts.lettering(ImageDraw.Draw(fill), text, box, layout.pt(.053), '#faf8f2',
                      rows=2, align='center', weight='bold', family='sans',
                      stroke=0, verbatim=True, leading=1.2)
    band = Image.alpha_composite(outline, fill)
    if ''.join(lines) != text:
        raise ValueError('caption no longer verbatim')
    return band



class SceneRenderer:
    def __init__(self,timeline,scene,index:int,total:int,source_line:str,work_dir:Path|None=None):
        self.scene=scene
        self.index=index
        self.total=total
        self.source_line=source_line
        self.work_dir=Path(work_dir) if work_dir else None
        self.layout=Layout(timeline.width,timeline.height)
        self.grid=Grid.of(timeline.width,timeline.height)
        self.style='canvas' if scene.layout=='canvas' else layouts.resolve(scene.layout)
        self.is_photo=bool(getattr(scene,'photo',''))
        self.photo_problem=''
        self.transition=scene.transition or 'cut'
        self._plates={}
        self._captions={}
        self._latest=None
        self.paper=self.style in ('closing','list','contrast','photo_plate') or (self.style=='statement' and index%3!=1)
        self.static=not self.is_photo or self.style=='photo_plate' or scene.photo_motion=='still'
        self.stages=[]
        if self.style=='canvas':
            self.static=False
            self._art=None
            return
        if self.style in ('list','contrast'):
            for i,word in enumerate(scene.keywords[:4 if self.style=='list' else 2]):
                hit=next((c.start for c in scene.captions if word in c.text),None)
                if hit is not None: self.stages.append((hit,i))
        if self.is_photo:
            if self.style not in (*layouts.PHOTO_LAYOUTS,'cover','closing'):
                raise PhotoError(f'incompatible image layout: {self.style}')
            self.paper = False
            self._init_photo(timeline, scene, self.style)
        elif self.style in layouts.PHOTO_LAYOUTS:
            raise PhotoError('missing image for '+self.style)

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
        from .photo import PhotoLayer, clamp
        path = self._photo_path(timeline, scene.photo)
        comp = photolayouts.build(resolved, self.grid, scene, index=self.index, total=self.total,
                                  photo_path=path, sources=self.source_line)
        layer: PhotoLayer = comp.layer
        # Pre-crop the union of all crop boxes this shot will ever visit, so per-frame
        # work resamples ~2.5 MP instead of a 24 MP original. Coordinates stay exact.
        iw, ih = layer.source.size
        boxes = []
        for z in (layer.zoom_from, layer.zoom_to):
            for dx in (0.0, layer.drift[0] * 0.5, layer.drift[0]):
                for dy in (0.0, layer.drift[1] * 0.5, layer.drift[1]):
                    for fx in (layer.focus[0] - abs(layer.drift[0]) * 0.5 + dx,
                               layer.focus[0] + abs(layer.drift[0]) * 0.5):
                        fy = clamp(layer.focus[1] + dy, 0.0, 1.0)
                        boxes.append(layer._crop(z, (clamp(fx, 0.0, 1.0), fy)))
        left = max(0, int(min(b[0] for b in boxes)) - 4)
        top = max(0, int(min(b[1] for b in boxes)) - 4)
        right = min(iw, int(max(b[2] for b in boxes)) + 4)
        bottom = min(ih, int(max(b[3] for b in boxes)) + 4)
        cw, ch = max(1, right - left), max(1, bottom - top)
        # Shift crop window back if we touched an image border (keeps all boxes inside).
        if left == 0 and right < iw:
            right = min(iw, left + cw)
        elif right == iw and left > 0:
            left = max(0, right - cw)
        if top == 0 and bottom < ih:
            bottom = min(ih, top + ch)
        elif bottom == ih and top > 0:
            top = max(0, bottom - ch)
        region = layer.source.crop((left, top, right, bottom))
        target_layer = PhotoLayer(region, layer.target, layer.focus, layer.zoom_from, layer.zoom_to, layer.drift)
        orig_crop = layer._crop
        def _crop(zoom, centre, _l=left, _t=top, _orig=orig_crop):
            ox0, oy0, ox1, oy1 = _orig(zoom, centre)
            return (ox0 - _l, oy0 - _t, ox1 - _l, oy1 - _t)
        target_layer._crop = _crop  # type: ignore[method-assign]
        # After the regional pre-crop, every resample is only ~1.2x upscale, so bilinear
        # is visually indistinguishable from bicubic and ~35% cheaper.
        target_layer.resample = Image.Resampling.BILINEAR
        comp.layer = target_layer
        self.photo = target_layer
        self.photo_target=comp.target
        self._photo_base=comp.base
        self._photo_rgb=comp.overlay.convert('RGB')
        self._photo_mask=comp.overlay.getchannel('A')

    def _photo_plate(self,moment):
        x,y,w,h=self.photo_target
        t=(moment-self.scene.start)/max(.01,self.scene.end-self.scene.start)
        crop=self.photo.frame(max(0,min(1,t)),(w,h))
        if self._photo_base is not None:
            canvas=self._photo_base.copy()
            canvas.paste(crop,(x,y))
        else:
            canvas=crop
        canvas.paste(self._photo_rgb,(0,0),self._photo_mask)
        return canvas

    def _caption_at(self,moment):
        for c in self.scene.captions:
            if c.start<=moment<c.end: return c.text
        return ''

    def _stage_index(self,moment):
        return max(((t,i) for t,i in self.stages if moment>=t),default=(0,-1))[1]

    def background_at(self,moment):
        if self.style=='canvas':
            from .director import pieces,frame
            s=self.scene
            if self._art is None:
                self._art=list(pieces(s.bg,s.layers,self.work_dir or '.',(self.layout.width,self.layout.height)))
            return frame(self._art,min(1,max(0,(moment-s.start)/max(.001,s.end-s.start))))
        stage=self._stage_index(moment)
        if stage not in self._plates:
            if self.is_photo:
                plate=self._photo_plate(moment)
            else:
                plate=layouts.LAYOUTS[self.style](self.grid,self.scene,index=self.index,total=self.total,
                                                  sources=self.source_line,stage=stage)
            if not self.static: return plate
            self._plates[stage]=plate
        return self._plates[stage]

    def captioned(self,image,moment,*,transition=False):
        text=self._caption_at(moment)
        if not text: return image
        if text not in self._captions:
            strip=caption_band(text,self.layout,Palette(),paper=False)
            self._captions[text]=(strip.convert('RGB'),strip.getchannel('A'))
        rgb,mask=self._captions[text]
        image=image.copy()
        image.paste(rgb,(0,self.layout.height-mask.height),mask)
        return image

    def frame(self,moment):
        key=(self._stage_index(moment),self._caption_at(moment))
        if self.static and self._latest and self._latest[0]==key:
            return self._latest[1]
        image=self.captioned(self.background_at(moment),moment)
        if self.static: self._latest=(key,image)
        return image

    def rendered_span(self, start_moment: float, count: int, fps: int) -> bytes:
        """Renders `count` consecutive frames starting at `start_moment` into one buffer."""
        out = bytearray()
        for k in range(count):
            out += self.frame(start_moment + k / fps).tobytes()
        return bytes(out)
