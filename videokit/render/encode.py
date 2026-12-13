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
        for scene, renderer in zip(timeline.scenes, renderers):
            count = max(1, int(round((scene.end - scene.start) * FPS)))
            for frame_index in range(count):
                moment = scene.start + frame_index / FPS
                frame = renderer.frame(moment)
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


def build_renderers(timeline: Timeline, source_line: str) -> Iterator[SceneRenderer]:
    # Keep only the active scene's plates, not 18-40 full-resolution caches at once.
    total = len(timeline.scenes)
    for index, scene in enumerate(timeline.scenes):
        yield SceneRenderer(timeline, scene, index, total, source_line)


def render(timeline: Timeline, source_line: str, audio_dir: Path, output: Path,
           preview: bool, frames_dir: Path | None = None) -> int:
    """Renders one timeline variant end to end."""
    return encode(timeline, build_renderers(timeline, source_line), _audio_inputs(timeline, audio_dir),
                  output, preview, frames_dir)


def _render_one(aspect: str, timeline: Timeline, source_line: str, audio_dir: Path,
                work_dir: Path, preview: bool) -> tuple[str, Path]:
    frames_dir = work_dir / f"frames_{aspect.replace(':', 'x')}"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    target = work_dir / f"video_{aspect.replace(':', 'x')}{'_preview' if preview else ''}.mp4"
    render(timeline, source_line, audio_dir, target, preview, frames_dir)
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