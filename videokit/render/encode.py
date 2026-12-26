"""Streams composed frames into FFmpeg; pads each scene's audio to its scene window."""

from __future__ import annotations

import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from collections.abc import Iterable, Iterator

from ..schemas import Timeline
from .draw import SceneRenderer

FPS = 30
# Transition half-length in seconds. Cross-dissolves and pushes sit centred on a cut.
TRANSITION_SECONDS = 0.42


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


def encode(timeline: Timeline, renderers: Iterable[SceneRenderer], audio: list[Path], output: Path,
           preview: bool, frames_dir: Path | None = None) -> int:
    """Encodes one aspect in a single FFmpeg pass from generated raw frames."""
    ffmpeg = which("ffmpeg")
    output.parent.mkdir(parents=True, exist_ok=True)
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
                "-crf", "27" if preview else "22", "-tune", "stillimage", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-t", f"{timeline.duration:.3f}",
                "-movflags", "+faststart", str(output)]

    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdin is not None
    written = 0
    keep_every = 0
    if frames_dir is not None:
        frames_dir.mkdir(parents=True, exist_ok=True)
        keep_every = max(1, int(timeline.duration * FPS) // 4)
    try:
        renderers = list(renderers)
        scenes = list(timeline.scenes)
        half = TRANSITION_SECONDS / 2.0
        # Every frame belongs to the scene whose window contains it. Within half a
        # second of the next scene's start, the next scene is already blended in at
        # its own opening moment, so a dissolve or push replaces the hard cut.
        total_frames = max(1, int(round(timeline.duration * FPS)))
        for frame_index in range(total_frames):
            moment = frame_index / FPS
            current = len(scenes) - 1
            for index, scene in enumerate(scenes):
                starts = index + 1 < len(scenes) and _blendable(scenes, index + 1) and scene.start + half <= scenes[index + 1].start
                own_start = scene.start - half if starts else scene.start
                if moment >= own_start:
                    current = index
            frame = _frame_at(moment, scenes, renderers, half, current)
            process.stdin.write(frame.tobytes())
            if keep_every and written % keep_every == 0:
                frame.save(frames_dir / f"sample_{written:05d}.png")
            written += 1
    except BrokenPipeError:
        pass
    finally:
        process.stdin.close()
    stderr = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
    code = process.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg failed ({code}): {stderr[-800:]}")
    return written


def _blendable(scenes, index: int) -> bool:
    """Whether the cut before scene ``index`` gets a motion transition."""
    if index <= 0 or index >= len(scenes):
        return False
    name = str(getattr(scenes[index], "transition", "cut") or "cut")
    return name in ("dissolve", "push_left", "push_up")


def _frame_at(moment: float, scenes, renderers, half: float, current: int):
    """Renders the frame at ``moment``; near a cut, blends the incoming scene in."""
    from PIL import Image

    own = renderers[current].frame(moment)
    if current + 1 >= len(scenes):
        return own
    if not _blendable(scenes, current + 1):
        return own
    boundary = scenes[current + 1].start
    delta = moment - (boundary - half)
    if delta < 0 or delta >= 2.0 * half:
        return own
    t = max(0.0, min(1.0, delta / (2.0 * half)))
    incoming = renderers[current + 1].frame(boundary + delta)
    name = str(getattr(scenes[current + 1], "transition", "cut") or "cut")
    return _transition(own, incoming, t, name)


def _transition(first, second, t: float, name: str):
    """Blends two full frames: cross-dissolve or a horizontal/vertical push.

    ``t`` runs 0..1 through the transition window; ``first`` is the outgoing frame
    and ``second`` the incoming one, so a push always travels the same direction.
    """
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


def build_renderers(timeline: Timeline, source_line: str, work_dir: Path | None = None) -> Iterator[SceneRenderer]:
    # Keep only the active scene's plates, not 18-40 full-resolution caches at once.
    total = len(timeline.scenes)
    for index, scene in enumerate(timeline.scenes):
        renderer = SceneRenderer(timeline, scene, index, total, source_line, work_dir=work_dir)
        yield renderer


def render(timeline: Timeline, source_line: str, audio_dir: Path, output: Path,
           preview: bool, frames_dir: Path | None = None, work_dir: Path | None = None) -> int:
    """Renders one timeline variant end to end."""
    return encode(timeline, build_renderers(timeline, source_line, work_dir),
                  _audio_inputs(timeline, audio_dir), output, preview, frames_dir)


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
    """Renders every requested aspect in parallel; each has its own frames and encoder."""
    outputs: dict[str, Path] = {}
    workers = min(len(variants), max(1, (os.cpu_count() or 2)))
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