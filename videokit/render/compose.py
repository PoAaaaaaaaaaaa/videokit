"""Fast deterministic rendering: one segment per shot, FFmpeg-native composition.

Why this architecture
---------------------
Previously Python resized a full-resolution JPEG on every frame (~25ms/frame), so a
3-minute cut spent 20-40 CPU-minutes on resampling. This module instead:

1. Plans one segment per shot (plus short blend windows for explicitly requested
   cross-dissolves between clean backgrounds). Segment frame counts sum to exactly
   `round(timeline.duration * FPS)`.
2. Draws each shot's artwork ONCE in Pillow (background plate, or title/scrim overlay).
   Camera moves run in FFmpeg's C `zoompan` on a pre-scaled photo, and subtitles are
   burned by `libass` (the FFmpeg `ass` filter) at their exact caption timestamps.
   Subtitles remain a character-for-character partition of the narration.
3. Encodes segments in parallel processes, joins their video streams with `-c:v copy`
   (bit-exact, zero re-encode), and muxes the measured narration audio.
4. Verifies the exact decoded frame count. Any failure automatically falls back to
   the reference frame-stream renderer (`encode.render_reference`).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image

from ..schemas import Timeline
from . import encode as ref_encode
from .draw import Layout, Palette, SceneRenderer, caption_band
from .photo import ease

MIN_BLEND_FRAMES = 6
SUB_FONT_FAMILY = "Noto Sans CJK SC"


def _stage_at(scene, style: str, moment: float) -> int:
    if style not in ("list", "contrast"):
        return -1
    words = scene.keywords[:4 if style == "list" else 2]
    stage = -1
    for i, word in enumerate(words):
        for c in scene.captions:
            if c.start <= moment and word and (word in c.text or word[:2] in c.text):
                stage = max(stage, i)
    return stage


def _moving_photo(renderer: SceneRenderer) -> bool:
    return (bool(renderer.is_photo) and renderer.style != "photo_plate"
            and renderer.scene.photo_motion != "still")


def _ass_time(seconds: float) -> str:
    s = max(0.0, seconds)
    cs = int(round(s * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    sec, centi = divmod(rem, 100)
    return f"{h}:{m:02d}:{sec:02d}.{centi:02d}"


def _ass_escape(text: str) -> str:
    return str(text).replace("{", "").replace("}", "").replace("\n", " ")


def _ass_path(filename: str) -> str:
    return filename.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _write_ass(path: Path, events: list[tuple[float, float, str]], w: int, h: int) -> None:
    """Writes a self-contained ASS subtitle file matching caption_band geometry.

    Subtitles use tight dark outline + warm white glyphs, centered near the bottom.
    They stay legible on both paper and night photography without a grey fog band.
    """
    font_size = max(18, round(min(w, h) * 0.056))
    margin_v = max(12, round(h * 0.078))
    margin_lr = round(w * 0.07)
    outline = max(2.0, round(min(w, h) * 0.0034, 1))
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {w}",
        f"PlayResY: {h}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Sub,{SUB_FONT_FAMILY},{font_size},&H00F6FAFF,&H00F6FAFF,&H00181208,&H00000000,-1,0,0,0,100,100,0.6,0,1,{outline},0,2,{margin_lr},{margin_lr},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for a, b, text in sorted(events, key=lambda e: (round(e[0], 3), -e[1])):
        if b - a >= 0.04 and text.strip():
            lines.append(f"Dialogue: 0,{_ass_time(a)},{_ass_time(b)},Sub,,0,0,0,,{_ass_escape(text)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


class _Planner:
    def __init__(self, timeline: Timeline, source_line: str, work_dir: Path, assets: Path):
        self.t = timeline
        self.w, self.h = timeline.width, timeline.height
        self.fps = ref_encode.FPS
        self.source_line = source_line
        self.work_dir = work_dir
        self.assets = assets
        self.assets.mkdir(parents=True, exist_ok=True)
        self.renderers: dict[int, SceneRenderer] = {}
        self.plates: dict[tuple, Path] = {}
        self.overlays: dict[int, Path] = {}
        self.photos: dict[int, dict] = {}
        self.bases: dict[int, Path] = {}
        self.base_is_full: dict[int, bool] = {}

    def renderer(self, i: int) -> SceneRenderer:
        if i not in self.renderers:
            s = self.t.scenes[i]
            self.renderers[i] = SceneRenderer(self.t, s, i, len(self.t.scenes), self.source_line, work_dir=self.work_dir)
        return self.renderers[i]

    def plate(self, i: int, moment: float, stage_override: int | None = None) -> Path:
        """Full shot background including caption-independent headline/credits."""
        r = self.renderer(i)
        stage = _stage_at(r.scene, r.style, moment) if stage_override is None else stage_override
        if r.style=='canvas':
            stage=round(moment*self.fps)
        key = (i, stage)
        if key not in self.plates:
            p = self.assets / f"bg_{i}_{stage}.png"
            if r.is_photo and r.style != "photo_plate" and stage == -1:
                # Static photo_full / photo_split: draw once from exact frame composition.
                img = r.background_at((r.scene.start + r.scene.end) / 2).convert("RGB")
            else:
                img = r.background_at(moment).convert("RGB")
            img.save(p, compress_level=1)
            if r.style=='canvas':
                r._art=None  # do not keep the previous scene's full-res layers in RAM
            self.plates[key] = p
        return self.plates[key]

    def overlay(self, i: int) -> Path:
        if i not in self.overlays:
            r = self.renderer(i)
            p = self.assets / f"ov_{i}.png"
            Image.merge("RGBA", (*r._photo_rgb.split(), r._photo_mask)).save(p, compress_level=1)
            self.overlays[i] = p
        return self.overlays[i]

    def base_image(self, i: int) -> tuple[Path, bool]:
        """Returns (path, is_full_frame_canvas) for motion photo compositing."""
        if i not in self.bases:
            r = self.renderer(i)
            p = self.assets / f"pbase_{i}.png"
            b = r._photo_base
            tx, ty, tw, th = r.photo_target
            is_full = False
            if b is not None:
                is_full = (b.size == (self.w, self.h) and (tx, ty) == (0, 0)
                           and (tw, th) == (self.w, self.h))
                b.save(p, compress_level=1)
            else:
                # photo_full has no static base plate: moving photo fills (0,0,w,h).
                Image.new("RGB", (self.w, self.h), (20, 28, 36)).save(p, compress_level=1)
            self.bases[i] = p
            self.base_is_full[i] = is_full
        return self.bases[i], self.base_is_full[i]

    def photo_info(self, i: int) -> dict:
        if i in self.photos:
            return self.photos[i]
        r = self.renderer(i)
        layer = r.photo
        orig = layer.source
        ow, oh = orig.size
        tx, ty, tw, th = r.photo_target
        pw, ph = int(round(tw * 1.16)), int(round(th * 1.16))
        boxes = [
            layer._crop(layer.zoom_from, (layer.focus[0] - abs(layer.drift[0]) * .5, layer.focus[1] - abs(layer.drift[1]) * .5)),
            layer._crop(layer.zoom_from, (layer.focus[0] + abs(layer.drift[0]) * .5, layer.focus[1] + abs(layer.drift[1]) * .5)),
            layer._crop(layer.zoom_to, (layer.focus[0], layer.focus[1])),
        ]
        cl = max(0.0, min(b[0] for b in boxes) - 8)
        ct = max(0.0, min(b[1] for b in boxes) - 8)
        cr = min(float(ow), max(b[2] for b in boxes) + 8)
        cb = min(float(oh), max(b[3] for b in boxes) + 8)
        ar = pw / max(1, ph)
        cw, ch = cr - cl, cb - ct
        if cw / max(1.0, ch) > ar:
            nh = cw / ar
            ct = max(0.0, min(oh - nh, ct - (nh - ch) / 2))
            ch = nh
        else:
            nw = ch * ar
            cl = max(0.0, min(ow - nw, cl - (nw - cw) / 2))
            cw = nw
        iw, ih = max(8, int(round(cw))), max(8, int(round(ch)))
        il = max(0, min(ow - iw, int(round(cl))))
        it = max(0, min(oh - ih, int(round(ct))))
        resized = orig.crop((il, it, il + iw, it + ih)).resize((pw, ph), Image.Resampling.LANCZOS)
        p = self.assets / f"photo_pre_{i}.jpg"
        resized.save(p, quality=95, subsampling=0)
        info = {"path": p, "pw": pw, "ph": ph, "scale": pw / max(1, iw), "il": il, "it": it,
                "ow": ow, "oh": oh, "target": (tx, ty, tw, th)}
        self.photos[i] = info
        return info

    def crop_state(self, i: int, sec: float) -> tuple[float, float, float]:
        r = self.renderer(i)
        layer = r.photo
        info = self.photo_info(i)
        s = self.t.scenes[i]
        e = ease((sec - s.start) / max(0.01, s.end - s.start))
        zoom = layer.zoom_from + (layer.zoom_to - layer.zoom_from) * e
        cx_n = layer.focus[0] + layer.drift[0] * (e - 0.5)
        cy_n = layer.focus[1] + layer.drift[1] * (e - 0.5)
        cw, ch = layer.base_w / zoom, layer.base_h / zoom
        ox0 = min(max(0.0, cx_n * info["ow"] - cw / 2), max(0.0, info["ow"] - cw))
        oy0 = min(max(0.0, cy_n * info["oh"] - ch / 2), max(0.0, info["oh"] - ch))
        pw, ph, k = info["pw"], info["ph"], info["scale"]
        # Map desired source crop back into pre-cropped, resized canvas coordinates.
        x_src = (ox0 - info["il"]) * k
        y_src = (oy0 - info["it"]) * k
        w_src = cw * k
        h_src = ch * k
        z_mag = pw / max(1.0, w_src)
        mx, my = max(0.0, pw - w_src), max(0.0, ph - h_src)
        x_px = min(max(0.0, x_src), mx)
        y_px = min(max(0.0, y_src), my)
        return z_mag, x_px, y_px

    def plan(self) -> list[dict]:
        scenes = self.t.scenes
        n = len(scenes)
        total_frames = max(1, int(round(self.t.duration * self.fps)))
        half_f = int(round(ref_encode.TRANSITION_SECONDS / 2.0 * self.fps))
        bounds = [0]
        for i in range(1, n):
            b = int(round(scenes[i].start * self.fps))
            b = max(bounds[-1] + 1, min(total_frames - (n - 1 - i), b))
            bounds.append(b)
        bounds.append(total_frames)

        # Transition windows: visual transitions between scene backgrounds. Caption
        # text is NEVER cross-faded; ASS renders it sharply on top of the blend.
        trans: dict[int, tuple[int, int, str]] = {}
        occupied = 0
        for j in range(1, n):
            b = bounds[j]
            name = str(getattr(scenes[j], "transition", "cut") or "cut")
            if name not in ("dissolve", "push_left", "push_up"):
                continue
            b0 = max(occupied, bounds[j - 1], b - half_f)
            b1 = min(bounds[j + 1], b + half_f)
            if b1 - b0 >= MIN_BLEND_FRAMES:
                # Avoid cross-dissolving two busy headlines (keeps type crisp).
                if name == "dissolve" and not ref_encode._blendable(scenes, j):
                    continue
                trans[j] = (b0, b1, name)
                occupied = b1

        jobs: list[dict] = []

        def caption_events(f_start: int, f_end: int) -> list[tuple[float, float, str]]:
            t0, t1 = f_start / self.fps, f_end / self.fps
            out = []
            for sc in scenes:
                if sc.end < t0 or sc.start > t1:
                    continue
                for c in sc.captions:
                    a, b = max(t0, c.start), min(t1, c.end)
                    if b > a:
                        out.append((round(a - t0, 3), round(b - t0, 3), c.text))
            return out

        def write_events(tag: str, events: list[tuple[float, float, str]]) -> str:
            f = self.assets / f"sub_{tag}_{len(jobs)}.ass"
            _write_ass(f, events, self.w, self.h)
            return str(f)

        def emit_still_span(i: int, a: int, b: int):
            if b <= a:
                return
            s = scenes[i]
            r = self.renderer(i)
            cuts = {a, b}
            if r.style in ("list", "contrast"):
                for word in s.keywords[:4 if r.style == "list" else 2]:
                    for c in s.captions:
                        if word and (word in c.text or word[:2] in c.text):
                            sf = int(round(c.start * self.fps))
                            if a < sf < b:
                                cuts.add(sf)
            pts = sorted(cuts)
            for x, y in zip(pts, pts[1:]):
                if y <= x:
                    continue
                stage = _stage_at(s, r.style, (x + y) / (2 * self.fps))
                ass = write_events(f"s{i}_{x}", caption_events(x, y))
                jobs.append({"kind": "still", "path": str(self.plate(i, (x + y) / (2 * self.fps), stage)),
                             "i": i, "f0": x, "cnt": y - x, "ass": ass})

        def emit_motion_span(i: int, a: int, b: int):
            if b <= a:
                return
            ass = write_events(f"m{i}_{a}", caption_events(a, b))
            jobs.append({"kind": "motion", "i": i, "f0": a, "cnt": b - a, "ass": ass})

        def emit_canvas(i, a, b):
            from .director import pieces
            s=scenes[i]
            parts=pieces(s.bg,s.layers,self.work_dir,(self.w,self.h))
            bg=self.assets / f'art_{i}.png'
            next(parts)[1].convert('RGB').save(bg,compress_level=1)
            overlays=[]
            for j,(layer,bitmap) in enumerate(parts):
                box=bitmap.getbbox()
                if not box:
                    continue
                path=self.assets / f'art_{i}_{j}.png'
                bitmap.crop(box).save(path,compress_level=1)
                overlays.append((str(path),layer,box[:2]))
            jobs.append(dict(kind='canvas' if overlays else 'still',path=str(bg),i=i,f0=a,
                             cnt=b-a,ass=write_events(f'c{i}',caption_events(a,b)),overlays=overlays))

        def emit_range(a: int, b: int):
            # [a, b) never crosses a transition window; it may cross scene bounds
            # only at non-transition scene boundaries.
            for i in range(n):
                x, y = max(a, bounds[i]), min(b, bounds[i + 1])
                if y <= x:
                    continue
                r = self.renderer(i)
                if r.style=='canvas':
                    emit_canvas(i,x,y)
                elif _moving_photo(r):
                    emit_motion_span(i, x, y)
                else:
                    emit_still_span(i, x, y)

        cursor = 0
        for j in sorted(trans):
            b0, b1, mode = trans[j]
            b0, b1 = max(cursor, b0), max(b0, b1)
            if b0 > cursor:
                emit_range(cursor, b0)
            if b1 <= b0:
                continue
            length = b1 - b0
            pa = self.plate(j - 1, b0 / self.fps)
            pb = self.plate(j, b1 / self.fps)
            ass = write_events(f"tr{j}", caption_events(b0, b1))
            jobs.append({"kind": "blend", "mode": mode, "pa": str(pa), "pb": str(pb),
                         "cnt": length, "ass": ass})
            cursor = b1
        if cursor < total_frames:
            emit_range(cursor, total_frames)

        # Assign sequential ids & output paths, then verify exact frame sum.
        rebuilt: list[dict] = []
        for jb in jobs:
            if int(jb["cnt"]) <= 0:
                continue
            jb = dict(jb)
            jb["id"] = len(rebuilt)
            jb["out"] = str(self.assets / f"seg_{jb['id']:04d}.mp4")
            rebuilt.append(jb)
        total_cnt = sum(jb["cnt"] for jb in rebuilt)
        assert total_cnt == total_frames, f"planned {total_cnt} frames != {total_frames}"
        self.total_frames = total_frames
        return rebuilt

    def _assert_contiguous(self, bounds, jobs, total_frames, scenes):
        # Recompute exact non-overlapping coverage per scene from absolute f0 where set.
        covered = [0] * total_frames
        pos = 0
        for jb in jobs:
            cnt = jb["cnt"]
            for f in range(pos, min(total_frames, pos + cnt)):
                covered[f] += 1
            pos += cnt
        if pos != total_frames or any(c != 1 for c in covered):
            raise RuntimeError(f"planner coverage error: covered_sum={pos}, expected={total_frames}")


def _run_segment(planner: _Planner, job: dict, fps: int, preview: bool) -> None:
    out = job["out"]
    cnt = job["cnt"]
    crf_still = "16" if not preview else "22"
    crf_photo = "20" if not preview else "25"
    ff = ref_encode.which("ffmpeg")

    def tail_frames() -> list[str]:
        # Stream copy requires the same reorder delay in every segment. ultrafast
        # defaults to no B frames, veryfast otherwise starts at negative DTS.
        return ["-frames:v", str(cnt), "-r", str(fps), "-an", "-video_track_timescale", str(fps),
                "-c:v", "libx264", "-preset", "ultrafast" if job["kind"] == "still" else "veryfast",
                "-crf", crf_still if job["kind"] == "still" else crf_photo,
                "-bf", "0", "-profile:v", "baseline", "-refs", "1", "-g", str(max(30, cnt)), "-threads", "2", "-pix_fmt", "yuv420p", out]

    ass = job.get("ass")
    ass_arg = f"ass='{_ass_path(ass)}'" if ass else "null"
    pad_dur = f"{cnt / fps + 0.25:.3f}"

    if job["kind"] == "still":
        vf = f"tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps},format=yuv420p,{ass_arg},trim=end_frame={cnt},setpts=N/({fps}*TB)"
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", job["path"], "-vf", vf, *tail_frames()]

    elif job['kind']=='canvas':
        # Cache each bitmap as a single input frame. FFmpeg framesync repeats the
        # last frame. No per-frame image decoding, typography or Python pipe.
        s=planner.t.scenes[job['i']]
        inputs=['-i',job['path']]
        chain=[f'[0:v]tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps},trim=end_frame={cnt},setpts=N/({fps}*TB),format=rgb24[c0]']
        length=s.end-s.start
        offset=job['f0']/fps-s.start
        for j,(path,l,(cx,cy)) in enumerate(job['overlays'],1):
            inputs.extend(['-i',path])
            a,b=l.get('time',[0,1])
            start=a*length-offset;stop=b*length-offset
            phase=f'clip((t-({start:.8f}))/{stop-start:.8f},0,1)'
            x,y=l['box'][:2];dx,dy=l.get('move',[0,0])
            sx,sy=planner.w/1600,planner.h/900
            xe=f'round({x*sx+cx:.6f}+({dx*sx:.6f})*{phase})' if dx else str(round(x*sx)+cx)
            ye=f'round({y*sy+cy:.6f}+({dy*sy:.6f})*{phase})' if dy else str(round(y*sy)+cy)
            enable=(f'gte(t,{start:.8f})' if a else '1')+'*'+(f'lt(t,{stop:.8f})' if b<1 else '1')
            chain.append(f"[c{j-1}][{j}:v]overlay=x='{xe}':y='{ye}':format=rgb:enable='{enable}':repeatlast=1[c{j}]")
        chain.append(f'[c{j}]format=yuv420p,{ass_arg},trim=end_frame={cnt},setpts=N/({fps}*TB)[o]')
        cmd=[ff,'-y','-hide_banner','-loglevel','error','-filter_complex_threads','1',*inputs,
             '-filter_complex',';'.join(chain),'-map','[o]',*tail_frames()]
    elif job["kind"] == "motion":
        i, f0 = job["i"], job["f0"]
        info = planner.photo_info(i)
        t_start = f0 / fps
        t_end = (f0 + max(1, cnt - 1)) / fps
        z0, x0, y0 = planner.crop_state(i, t_start)
        z1, x1, y1 = planner.crop_state(i, t_end)
        denom = max(1, cnt - 1)
        # zoompan `on` counts output frames starting at 0 for this segment. Because
        # crop_state is linearly interpolated between segment endpoints, absolute
        # continuity across segments of the same scene is preserved within 1e-4.
        z_expr = f"{z0:.6f}+({z1 - z0:.6f})*on/{denom}"
        x_expr = f"{x0:.3f}+({x1 - x0:.3f})*on/{denom}"
        y_expr = f"{y0:.3f}+({y1 - y0:.3f})*on/{denom}"
        tx, ty, tw, th = info["target"]
        zp = (f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={cnt}:s={tw}x{th}:fps={fps},"
              f"trim=start_frame=0:end_frame={cnt},setpts=N/({fps}*TB),format=rgba")
        inputs = ["-i", str(info["path"])]
        if planner.renderer(i).style == "photo_split":
            base_path, _ = planner.base_image(i)
            # Left column is photo (0..tx+tw), right column is warm paper background.
            # Base image is full 1920x1080 paper canvas; paste moving photo at (tx,ty),
            # then overlay text/scrim, then subtitles.
            inputs += ["-i", str(base_path), "-i", str(planner.overlay(i))]
            vf = (f"[0:v]{zp}[mv];[1:v]tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps},format=rgba[bs];"
                  f"[2:v]tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps},format=rgba[ov];"
                  f"[bs][mv]overlay={tx}:{ty}:shortest=1[base];"
                  f"[base][ov]overlay=0:0:shortest=1,format=yuv420p,{ass_arg}[out]")
        else:
            inputs += ["-i", str(planner.overlay(i))]
            vf = (f"[0:v]{zp},format=yuv420p[mv];[1:v]tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps}[ov];"
                  f"[mv][ov]overlay=0:0:shortest=1,format=yuv420p,{ass_arg}[out]")
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", *inputs,
               "-filter_complex", vf, "-map", "[out]", *tail_frames()]

    else:  # blend
        mode = job.get("mode", "dissolve")
        ass_filter = f",{ass_arg}" if ass else ""
        dur_s = f"{cnt / fps:.6f}"
        if mode == "push_left":
            xfade = f"xfade=transition=slideleft:duration={dur_s}:offset=0"
        elif mode == "push_up":
            xfade = f"xfade=transition=slideup:duration={dur_s}:offset=0"
        else:
            xfade = f"xfade=transition=fade:duration={dur_s}:offset=0"
        vf = (f"[0:v]tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps},format=yuv420p,trim=end_frame={cnt}[a];"
              f"[1:v]tpad=stop_mode=clone:stop_duration={pad_dur},fps={fps},format=yuv420p,trim=end_frame={cnt}[b];"
              f"[a][b]{xfade},format=yuv420p{ass_filter},trim=end_frame={cnt}[o]")
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error",
               "-i", job["pa"], "-i", job["pb"], "-filter_complex", vf, "-map", "[o]", *tail_frames()]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if proc.returncode != 0 or not Path(out).is_file():
        raise RuntimeError(f"segment {job['id']} ({job['kind']}) failed ({proc.returncode}): {proc.stderr[-400:]}")


def _verify_sample_points(timeline: Timeline, count: int = 4) -> list[int]:
    """Pick 4 frame indices guaranteed to sit inside active caption windows."""
    total = len(timeline.scenes)
    fps = ref_encode.FPS
    max_f = int(round(timeline.duration * fps)) - 1
    indexes = sorted({0, total // 3, (2 * total) // 3, total - 1})
    picks: list[int] = []
    for idx in indexes:
        s = timeline.scenes[idx]
        caps = s.captions
        if caps:
            c = caps[len(caps) // 2]
            t = (c.start + c.end) / 2.0
        else:
            t = (s.start + s.end) / 2.0
        f = min(max_f, max(0, int(round(t * fps))))
        if f not in picks:
            picks.append(f)
    # Ensure at least `count` distinct in-caption frames when captions exist.
    for s in timeline.scenes:
        if len(picks) >= count:
            break
        for c in s.captions:
            f = min(max_f, max(0, int(round((c.start + c.end) / 2.0 * fps))))
            if f not in picks:
                picks.append(f)
                break
    return sorted(picks)[:count]


def render(timeline: Timeline, source_line: str, audio_dir: Path, output: Path,
           preview: bool, frames_dir: Path | None = None, work_dir: Path | None = None) -> int:
    from . import encode as ref

    work_root = Path(work_dir) if work_dir else Path(audio_dir).parent
    work_root.mkdir(parents=True, exist_ok=True)
    assets = Path(tempfile.mkdtemp(prefix="vk_seg_", dir=str(work_root)))
    try:
        planner = _Planner(timeline, source_line, work_root, assets)
        jobs = planner.plan()
        expected = planner.total_frames
        cpu = os.cpu_count() or 4
        workers = max(1, min(6, max(2, cpu // 2)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(lambda j: _run_segment(planner, j, ref_encode.FPS, preview), jobs))

        vlist = assets / "video_concat.txt"
        vlist.write_text("".join(f"file '{j['out']}'\n" for j in jobs), encoding="utf-8")
        video_only = assets / "video_only.mp4"
        p = subprocess.run([ref.which("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
                            "-f", "concat", "-safe", "0", "-i", str(vlist), "-c", "copy",
                            "-video_track_timescale", str(ref_encode.FPS), str(video_only)],
                           capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise RuntimeError(f"video concat failed: {p.stderr[-400:]}")

        audio_paths = ref._audio_inputs(timeline, audio_dir)
        command = [ref.which("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_only)]
        for ap in audio_paths:
            command += ["-i", str(ap)]
        filters: list[str] = []
        labels: list[str] = []
        for index, scene in enumerate(timeline.scenes):
            window = round(scene.end - scene.start, 3)
            filters.append(f"[{index + 1}:a]apad=whole_dur={window:.3f},atrim=0:{window:.3f},asetpts=N/SR/TB[a{index}]")
            labels.append(f"[a{index}]")
        filters.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]")
        command += ["-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[aout]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                    "-t", f"{timeline.duration:.3f}", "-movflags", "+faststart", str(output)]
        output.parent.mkdir(parents=True, exist_ok=True)
        p = subprocess.run(command, capture_output=True, text=True, timeout=180)
        if p.returncode != 0 or not output.is_file():
            raise RuntimeError(f"mux failed: {p.stderr[-400:]}")

        count_proc = subprocess.run(
            [ref.which("ffprobe"), "-v", "error", "-select_streams", "v:0",
             "-show_frames", "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", str(output)],
            capture_output=True, text=True, timeout=max(120, int(timeline.duration)))
        if count_proc.returncode or count_proc.stderr.strip():
            raise RuntimeError(f"output decode error: {count_proc.stderr[-300:]}")
        pts = [float(frame["best_effort_timestamp_time"]) for frame in json.loads(count_proc.stdout)["frames"]]
        actual = len(pts)
        if any(abs(t-i/ref_encode.FPS) > 0.001 for i,t in enumerate(pts)):
            raise RuntimeError("non-uniform presentation timestamps")
        if actual != expected:
            raise RuntimeError(f"frame count mismatch: got {actual}, expected {expected}")

        if frames_dir is not None:
            frames_dir.mkdir(parents=True, exist_ok=True)
            for old in frames_dir.glob("*.png"):
                old.unlink(missing_ok=True)
            # Extract at caption midpoints using exact frame selection in ONE decode pass.
            pts = _verify_sample_points(timeline, 4)
            expr = "+".join(f"eq(n\\,{f})" for f in pts)
            subprocess.run([ref.which("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
                            "-i", str(output), "-vf", f"select='{expr}'", "-vsync", "0",
                            str(frames_dir / "sample_%02d.png")],
                           capture_output=True, text=True, timeout=120)
        shutil.rmtree(assets, ignore_errors=True)
        return expected
    except Exception as error:
        shutil.rmtree(assets, ignore_errors=True)
        print(f"[videokit] fast composer fell back to reference renderer: {error}", flush=True)
        return ref.render_reference(timeline, source_line, audio_dir, output, preview, frames_dir, work_dir)
