"""Streams composed frames into FFmpeg; pads each scene's audio to its scene window."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from ..schemas import Timeline
from .draw import Layout, Palette, background, body, caption_band, header, progress

FPS = 30


def which(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise RuntimeError(f"{binary} is not available on PATH")
    return path


class SceneLayer:
    """Precomputes every static layer once per scene, so each frame only composites."""

    def __init__(self, timeline: Timeline, scene, index: int, total: int,
                 on_screen: tuple[str, list[str]], source_line: str, palette: Palette):
        self.layout = Layout(timeline.width, timeline.height)
        self.palette = palette
        self.total_duration = timeline.duration
        base = background(self.layout, palette, index, total).convert("RGBA")
        base = Image.alpha_composite(
            base,
            body(scene.layout, on_screen[0], on_screen[1], self.layout, palette, source_line),
        )
        draw = ImageDraw.Draw(base)
        header(draw, self.layout, index + 1, total, palette)
        self.base = base.convert("RGB")
        self.strips: list[tuple[float, float, Image.Image]] = [
            (caption.start, caption.end, caption_band(caption.text, self.layout))
            for caption in scene.captions
        ]

    def _strip_at(self, absolute_moment: float) -> Image.Image | None:
        for start, end, layer in self.strips:
            if start <= absolute_moment <= end:
                return layer
        return self.strips[-1][2] if self.strips else None

    def frame(self, absolute_moment: float) -> Image.Image:
        """Composites only the changing parts (caption strip, progress) onto the cached base."""
        image = self.base.convert("RGBA")
        strip = self._strip_at(absolute_moment)
        if strip is not None:
            image = Image.alpha_composite(image, strip)
        fraction = absolute_moment / max(0.001, self.total_duration)
        image = Image.alpha_composite(image, progress(self.layout, fraction, self.palette))
        return image.convert("RGB")


def _layers(timeline: Timeline, on_screen: dict[str, tuple[str, list[str]]], source_line: str) -> list[SceneLayer]:
    palette = Palette()
    total = len(timeline.scenes)
    return [
        SceneLayer(timeline, scene, index, total, on_screen.get(scene.id, (scene.id, [])), source_line, palette)
        for index, scene in enumerate(timeline.scenes)
    ]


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


def encode(timeline: Timeline, layers: list[SceneLayer], audio: list[Path], output: Path,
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
        window = scene.end - scene.start
        filters.append(f"[{index + 1}:a]apad=whole_dur={window:.3f},atrim=0:{window:.3f},asetpts=N/SR/TB[a{index}]")
        labels.append(f"[a{index}]")
    filters.append("".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]")
    command += ["-filter_complex", ";".join(filters), "-map", "0:v", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "veryfast" if preview else "medium",
                "-crf", "26" if preview else "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "128k", "-t", f"{timeline.duration:.3f}",
                "-movflags", "+faststart", str(output)]

    process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdin is not None
    written = 0
    keep_every = 0
    if frames_dir is not None:
        frames_dir.mkdir(parents=True, exist_ok=True)
        keep_every = max(1, int(timeline.duration * FPS) // 3)
    try:
        for index, scene in enumerate(timeline.scenes):
            layer = layers[index]
            count = max(1, int(round((scene.end - scene.start) * FPS)))
            for frame_index in range(count):
                moment = scene.start + frame_index / FPS
                frame = layer.frame(moment)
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


def render(timeline: Timeline, on_screen: dict[str, tuple[str, list[str]]], source_line: str,
           audio_dir: Path, output: Path, preview: bool, frames_dir: Path | None = None) -> int:
    """Renders one timeline variant end to end."""
    layers = _layers(timeline, on_screen, source_line)
    return encode(timeline, layers, _audio_inputs(timeline, audio_dir), output, preview, frames_dir)


def render_all(variants: list[tuple[str, Timeline]], on_screen: dict[str, tuple[str, list[str]]],
               source_line: str, audio_dir: Path, work_dir: Path, preview: bool) -> dict[str, Path]:
    """Renders every requested aspect, reusing narration and captions across both."""
    outputs: dict[str, Path] = {}
    for aspect, timeline in variants:
        frames_dir = work_dir / f"frames_{aspect.replace(':', 'x')}"
        if frames_dir.exists():
            shutil.rmtree(frames_dir)
        target = work_dir / f"video_{aspect.replace(':', 'x')}{'_preview' if preview else ''}.mp4"
        render(timeline, on_screen, source_line, audio_dir, target, preview, frames_dir)
        outputs[aspect] = target
    return outputs