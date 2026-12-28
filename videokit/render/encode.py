"""Streams composed frames into FFmpeg; pads each scene's audio to its scene window.

Speed architecture (deterministic, frame-for-frame identical to serial rendering):
- Every output frame index k (at t = k / FPS) maps to exactly one logical job:
  - a static span (same scene, same caption, same stage highlight, no transition)
  - a transition window around a cut
  - a moving photo frame at a specific clock moment
- Static spans are rendered once in the parent and their bytes repeated straight
  into FFmpeg (no per-frame redraw, no pipe-copy overhead per frame).
- Moving spans are dispatched in small ordered chunks to forked worker processes
  (no Python threads, no SysV semaphores — works in proot and on GitHub Ubuntu).
  Workers build only the SceneRenderers they need and retire them after the chunk.
- The parent writes every chunk to FFmpeg in strict frame-index order. If fork is
  unavailable or a worker exits abnormally, that chunk is rendered inline in the
  parent instead, so parallelism can never break a build.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collections.abc import Iterable, Iterator

from PIL import Image

from ..schemas import Timeline
from .draw import SceneRenderer

FPS = 30
TRANSITION_SECONDS = 0.42
# Keep chunks short enough that workers retire heavy photo layers promptly.
MAX_CHUNK_FRAMES = 18
MAX_IN_FLIGHT_CHUNKS = 5


def which(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise RuntimeError(f"{binary} is not available on PATH")
    return path


def _audio_inputs(timeline: Timeline, audio_dir: Path) -> list[Path]:
    sources: list[Path] = []
    for scene in timeline.scenes:
        path = Path(scene.audio)
        if not path.is_absolute():
            path = audio_dir / path.name
        if not path.exists():
            raise RuntimeError(f"missing narration audio for {scene.id}: {path}")
        sources.append(path)
    return sources


def _frame_at(moment: float, scenes, renderers, half: float, current: int):
    """Blend plates across the cut, but never dissolve one subtitle into another."""
    for j in (current, current + 1):
        if half > 0 and _blendable(scenes, j):
            delta = moment - scenes[j].start
            if -half <= delta < half:
                a = renderers[j - 1].background_at(moment)
                b = renderers[j].background_at(moment)
                mixed = _transition(a, b, (delta + half) / (2 * half), scenes[j].transition)
                return renderers[current].captioned(mixed, moment, transition=True)
    return renderers[current].frame(moment)


def _blendable(scenes, index: int) -> bool:
    """Whether the cut before scene ``index`` gets a motion transition."""
    if index <= 0 or index >= len(scenes):
        return False
    name = str(getattr(scenes[index], "transition", "cut") or "cut")
    if name == "dissolve":
        prev, cur = scenes[index - 1], scenes[index]

        def has_title(shot):
            return bool(getattr(shot, "on_screen", "")) and not (
                getattr(shot, "layout", "") == "photo_full" and getattr(shot, "photo_clean", False))

        if getattr(cur,'layout','')=='canvas':
            return True
        if has_title(prev) and has_title(cur):
            return False
        if getattr(prev, "photo", "") and prev.photo == getattr(cur, "photo", ""):
            return (prev.photo_motion == cur.photo_motion == "still" and prev.photo_focus == cur.photo_focus
                    and {prev.layout, cur.layout} <= {"cover", "hook", "photo_full", "closing", "summary"}
                    and prev.photo_credit == cur.photo_credit)
    return name in ("dissolve", "push_left", "push_up")


def _transition(first, second, t: float, name: str):
    from PIL import Image
    eased = t * t * (3.0 - 2.0 * t)
    if name == "dissolve":
        return Image.blend(first, second, eased)
    width, height = first.size
    if name == "push_up":
        offset = int(round(height * eased))
        canvas = Image.new("RGB", (width, height))
        canvas.paste(first, (0, -offset))
        canvas.paste(second, (0, height - offset))
        return canvas
    offset = int(round(width * eased))
    canvas = Image.new("RGB", (width, height))
    canvas.paste(first, (-offset, 0))
    canvas.paste(second, (width - offset, 0))
    return canvas


class _LocalRendererCache:
    """Holds at most 3 SceneRenderers at once so photo layers do not pile up."""

    def __init__(self, timeline: Timeline, source_line: str, work_dir: Path | None):
        self.timeline = timeline
        self.source_line = source_line
        self.work_dir = work_dir
        self.items: dict[int, SceneRenderer] = {}
        self.order: list[int] = []

    def get(self, index: int) -> SceneRenderer:
        if index in self.items:
            return self.items[index]
        scene = self.timeline.scenes[index]
        renderer = SceneRenderer(self.timeline, scene, index, len(self.timeline.scenes),
                                 self.source_line, work_dir=self.work_dir)
        self.items[index] = renderer
        self.order.append(index)
        while len(self.order) > 3:
            oldest = self.order.pop(0)
            if oldest != index:
                self.items.pop(oldest, None)
        return renderer

    def render(self, jobs: list[tuple[int, int]]) -> bytes:
        scenes = self.timeline.scenes
        half = TRANSITION_SECONDS / 2.0
        out = bytearray()
        for fi, current in jobs:
            moment = fi / FPS
            rr = {idx: self.get(idx) for idx in (max(0, current - 1), current, min(len(scenes) - 1, current + 1))}
            ordered = [rr.get(idx) or rr[current] for idx in range(len(scenes))]
            frame = _frame_at(moment, scenes, _IndexMap(rr), half, current)
            out += frame.tobytes()
        return bytes(out)


class _IndexMap(dict):
    """Maps integer indices to cached renderers for _frame_at."""

    def __init__(self, mapping):
        super().__init__()
        self.mapping = mapping

    def __getitem__(self, key):
        return self.mapping[key]


def _static_key(timeline: Timeline, fi: int, current: int, half: float) -> tuple | None:
    """Returns a cache key iff frame `fi` is guaranteed pixel-identical across its run."""
    scenes = timeline.scenes
    for j in (current, current + 1):
        if half > 0 and _blendable(scenes, j) and -half <= fi / FPS - scenes[j].start < half:
            return None
    sc = scenes[current]
    if sc.layout=='canvas':
        return None
    moment = fi / FPS
    is_photo_motion = bool(getattr(sc, "photo", "")) and getattr(sc, "photo_motion", "zoom_in") != "still"
    if is_photo_motion and layouts_style(sc.layout) != "photo_plate":
        return None
    cap = ""
    for c in sc.captions:
        if c.start <= moment < c.end:
            cap = c.text
            break
    # Stage highlight changes over caption time in list/contrast.
    stage = -1
    style = layouts_style(sc.layout)
    if style in ("list", "contrast"):
        words = sc.keywords[:4 if style == "list" else 2]
        for i, w in enumerate(words):
            for c in sc.captions:
                if c.start <= moment and w in c.text:
                    stage = max(stage, i)
    return (current, cap, stage)


def layouts_style(layout: str) -> str:
    from . import layouts
    return layouts.resolve(layout)


def _make_plan(timeline: Timeline, total_frames: int) -> list[tuple[tuple | None, list[tuple[int, int]]]]:
    """Groups all frames into [(static_key_or_None, [(frame_index, scene_idx), ...]), ...]."""
    scenes = timeline.scenes
    half = TRANSITION_SECONDS / 2.0
    plan = []
    current = 0
    for fi in range(total_frames):
        moment = fi / FPS
        while current + 1 < len(scenes) and moment >= scenes[current + 1].start:
            current += 1
        key = _static_key(timeline, fi, current, half)
        if plan and plan[-1][0] == key and key is not None:
            plan[-1][1].append((fi, current))
        elif plan and key is None and plan[-1][0] is None and len(plan[-1][1]) < MAX_CHUNK_FRAMES:
            plan[-1][1].append((fi, current))
        else:
            plan.append((key, [(fi, current)]))
    # Merge adjacent dynamic chunks up to MAX_CHUNK_FRAMES to amortise fork cost.
    merged: list[tuple[tuple | None, list[tuple[int, int]]]] = []
    for key, jobs in plan:
        if key is None and merged and merged[-1][0] is None and len(merged[-1][1]) + len(jobs) <= MAX_CHUNK_FRAMES:
            merged[-1][1].extend(jobs)
        else:
            merged.append((key, jobs))
    return merged


def _render_inline(timeline: Timeline, jobs: list[tuple[int, int]], source_line: str,
                   work_dir: Path | None, cache: _LocalRendererCache | None) -> bytes:
    scenes = timeline.scenes
    half = TRANSITION_SECONDS / 2.0
    out = bytearray()
    for fi, current in jobs:
        moment = fi / FPS
        indices = [i for i in (current - 1, current, current + 1) if 0 <= i < len(scenes)]
        mapping = {i: cache.get(i) for i in indices} if cache is not None else {
            i: SceneRenderer(timeline, scenes[i], i, len(scenes), source_line, work_dir=work_dir) for i in indices
        }
        frame = _frame_at(moment, scenes, _IndexMap(mapping), half, current)
        out += frame.tobytes()
    return bytes(out)


def _fork_chunk(timeline: Timeline, jobs: list[tuple[int, int]], source_line: str,
                work_dir: Path | None) -> tuple[int, int] | None:
    """Forks one worker; returns (pid, read_fd) or None when fork is unavailable."""
    if not hasattr(os, "fork"):
        return None
    try:
        rfd, wfd = os.pipe()
        pid = os.fork()
    except OSError:
        return None
    if pid == 0:
        # Child process: never touch FFmpeg's stdin or parent's stderr pipe.
        devnull = os.open(os.devnull, os.O_WRONLY)
        code = 0
        try:
            os.close(rfd)
            os.dup2(devnull, 1)
            worker_cache = _LocalRendererCache(timeline, source_line, work_dir)
            scenes = timeline.scenes
            half = TRANSITION_SECONDS / 2.0
            # Group consecutive frames by active scene set to keep background caches warm.
            for fi, current in jobs:
                moment = fi / FPS
                mapping = {i: worker_cache.get(i) for i in (current - 1, current, current + 1) if 0 <= i < len(scenes)}
                frame = _frame_at(moment, scenes, _IndexMap(mapping), half, current)
                view = memoryview(frame.tobytes())
                while view:
                    written = os.write(wfd, view)
                    view = view[written:]
        except BaseException:
            code = 1
        finally:
            try:
                os.close(wfd)
            except OSError:
                pass
            if devnull > 2:
                try:
                    os.close(devnull)
                except OSError:
                    pass
            os._exit(code)
    os.close(wfd)
    return pid, rfd


def _write_all(pipe, data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            pipe.write(view)
            break
        except BlockingIOError:
            continue


def encode(timeline: Timeline, renderers: Iterable[SceneRenderer], audio: list[Path], output: Path,
           preview: bool, frames_dir: Path | None = None, *, source_line: str | None = None,
           work_dir: Path | None = None) -> int:
    """Encodes one aspect in a single FFmpeg pass from generated raw frames."""
    ffmpeg = which("ffmpeg")
    output.parent.mkdir(parents=True, exist_ok=True)
    cpu = os.cpu_count() or 4
    x264_threads = max(2, min(4, cpu // 2))
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{timeline.width}x{timeline.height}",
               "-r", str(FPS), "-i", "-"]
    for path in audio:
        command += ["-i", str(path)]
    filters: list[str] = []
    labels: list[str] = []
    for index, scene in enumerate(timeline.scenes):
        window = round(scene.end - scene.start, 3)
        filters.append(f"[{index + 1}:a]apad=whole_dur={window:.3f},atrim=0:{window:.3f},asetpts=N/SR/TB[a{index}]")
        labels.append(f"[a{index}]")
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]")
    command += ["-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "veryfast" if preview else "faster",
                "-crf", "26" if preview else "21", "-tune", "stillimage",
                "-threads", str(x264_threads), "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-t", f"{timeline.duration:.3f}",
                "-movflags", "+faststart", str(output)]

    total_frames = max(1, int(round(timeline.duration * FPS)))
    frame_bytes = timeline.width * timeline.height * 3
    plan = _make_plan(timeline, total_frames)
    keep_every = 0
    if frames_dir is not None:
        frames_dir.mkdir(parents=True, exist_ok=True)
        keep_every = max(1, total_frames // 4)

    local_cache = _LocalRendererCache(timeline, source_line or "", work_dir)
    written = 0
    stderr_file = tempfile.TemporaryFile()
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_file)
    assert process.stdin is not None

    inflight: deque = deque()

    def emit(blob: bytes, jobs: list[tuple[int, int]], nonlocal_written: int) -> int:
        if keep_every and frames_dir is not None:
            for k, (fi, _) in enumerate(jobs):
                if fi % keep_every == 0:
                    fr = Image.frombytes("RGB", (timeline.width, timeline.height),
                                         blob[k * frame_bytes:(k + 1) * frame_bytes])
                    fr.save(frames_dir / f"sample_{fi:05d}.png")
        process.stdin.write(blob)
        return nonlocal_written + len(jobs)

    try:
        plan_pos = 0
        while plan_pos < len(plan) or inflight:
            # Drain one completed/in-flight worker result in FIFO order before launching more.
            if inflight and (plan_pos >= len(plan) or plan[plan_pos][0] is not None or len(inflight) >= MAX_IN_FLIGHT_CHUNKS):
                pid, rfd, count, jobs = inflight.popleft()
                needed = count * frame_bytes
                buf = bytearray()
                while len(buf) < needed:
                    part = os.read(rfd, min(needed - len(buf), 4 * 1024 * 1024))
                    if not part:
                        break
                    buf.extend(part)
                os.close(rfd)
                _, status = os.waitpid(pid, 0)
                if len(buf) != needed or status != 0:
                    buf = bytearray(_render_inline(timeline, jobs, source_line or "", work_dir, local_cache))
                written = emit(bytes(buf), jobs, written)
                continue

            if plan_pos >= len(plan):
                break
            key, jobs = plan[plan_pos]
            if key is not None:
                # Static span: render once (usually cached in SceneRenderer) and repeat bytes.
                written = emit(_render_inline(timeline, jobs, source_line or "", work_dir, local_cache), jobs, written)
                plan_pos += 1
                continue
            forked = _fork_chunk(timeline, jobs, source_line or "", work_dir) if hasattr(os, "fork") else None
            if forked is None:
                written = emit(_render_inline(timeline, jobs, source_line or "", work_dir, local_cache), jobs, written)
            else:
                inflight.append((forked[0], forked[1], len(jobs), jobs))
            plan_pos += 1

        process.stdin.close()
    except BrokenPipeError:
        pass
    finally:
        for pid, rfd, _, _ in inflight:
            try:
                os.close(rfd)
            except OSError:
                pass
            try:
                os.waitpid(pid, 0)
            except OSError:
                pass
    stderr_file.seek(0)
    stderr = stderr_file.read().decode("utf-8", "replace")
    stderr_file.close()
    code = process.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg failed ({code}): {stderr[-800:]}")
    return written


def build_renderers(timeline: Timeline, source_line: str, work_dir: Path | None = None) -> Iterator[SceneRenderer]:
    total = len(timeline.scenes)
    for index, scene in enumerate(timeline.scenes):
        renderer = SceneRenderer(timeline, scene, index, total, source_line, work_dir=work_dir)
        yield renderer


def render_reference(timeline: Timeline, source_line: str, audio_dir: Path, output: Path,
                     preview: bool, frames_dir: Path | None = None, work_dir: Path | None = None) -> int:
    """Reference frame-stream renderer (also used as automatic fallback)."""
    return encode(timeline, None, _audio_inputs(timeline, audio_dir), output, preview, frames_dir,
                  source_line=source_line, work_dir=work_dir or audio_dir.parent)


def render(timeline: Timeline, source_line: str, audio_dir: Path, output: Path,
           preview: bool, frames_dir: Path | None = None, work_dir: Path | None = None) -> int:
    """Renders one timeline variant via the fast FFmpeg compositor (with fallback)."""
    from . import compose
    return compose.render(timeline, source_line, audio_dir, output, preview, frames_dir, work_dir)


def _render_one(aspect: str, timeline: Timeline, source_line: str, audio_dir: Path,
                work_dir: Path, preview: bool) -> tuple[str, Path]:
    frames_dir = work_dir / f"frames_{aspect.replace(':', 'x')}"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    target = work_dir / f"video_{aspect.replace(':', 'x')}{'_preview' if preview else ''}.mp4"
    render(timeline, source_line, audio_dir, target, preview, frames_dir, work_dir=work_dir)
    return aspect, target


def render_all(variants: list[tuple[str, Timeline]], source_line: str, audio_dir: Path,
               work_dir: Path, preview: bool) -> dict[str, Path]:
    """Renders every requested aspect in parallel; each has its own encoder."""
    outputs: dict[str, Path] = {}
    workers = min(len(variants), max(1, (os.cpu_count() or 2) // 4))
    if workers <= 1 or len(variants) == 1:
        for aspect, timeline in variants:
            key, target = _render_one(aspect, timeline, source_line, audio_dir, work_dir, preview)
            outputs[key] = target
        return outputs
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_render_one, aspect, timeline, source_line, audio_dir, work_dir, preview)
            for aspect, timeline in variants
        ]
        for future in futures:
            key, target = future.result()
            outputs[key] = target
    return outputs
