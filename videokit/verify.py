"""Acceptance checks: geometry, tracks, 3-minute floor, caption visibility by frame sampling."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from PIL import Image, ImageStat

from .schemas import MIN_DURATION, Timeline, VerifyReport

ALLOWED = {
    "9x16": {(1080, 1920), (540, 960)},
    "16x9": {(1920, 1080), (960, 540)},
}


def probe(path: Path) -> dict:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr[-400:]}")
    return json.loads(result.stdout)


def caption_visible(frame_path: Path, width: int, height: int) -> bool:
    """Measure ink contrast in the reserved subtitle area on paper and dark frames."""
    with Image.open(frame_path) as image:
        area=image.convert('L').crop((int(width*.075),int(height*.824),int(width*.925),int(height*.962)))
        bins=area.histogram()
        floor=max(8,int(area.width*area.height*.001))
        return sum(bins[:110])>floor and sum(bins[175:])>floor


def sample_frames(path: Path, timeline: Timeline, out_dir: Path, samples: int = 4) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    picked: list[Path] = []
    total = len(timeline.scenes)
    indexes = sorted({0, total // 3, (2 * total) // 3, total - 1})[:samples]
    for order, index in enumerate(indexes):
        scene = timeline.scenes[index]
        if scene.captions:
            mid = len(scene.captions) // 2
            cap = scene.captions[mid]
            moment = min(scene.end - 0.05, (cap.start + cap.end) / 2)
        else:
            moment = (scene.start + scene.end) / 2
        target = out_dir / f"sample_{order}.png"
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{moment:.2f}",
             "-i", str(path), "-frames:v", "1", str(target)],
            capture_output=True, text=True, timeout=120,
        )
        if target.exists():
            picked.append(target)
    return picked


def photo_problems(path: Path, timeline: Timeline, work_dir: Path) -> list[str]:
    """Fails when a photo scene shipped a frame that is not actually a photograph.

    A missing or unreadable image silently falls back to a typographic frame, which
    is the right render but the wrong cut: the writer asked for a photograph and the
    viewer got type. Sampling the rendered file is the only check that sees what
    shipped, so it reads the real output rather than the intent.
    """
    problems: list[str] = []
    def window(scene):
        candidates=[l for l in (scene.layers or []) if 'file' in l and l.get('opacity',1)>.5]
        return max(candidates,key=lambda l:l['box'][2]*l['box'][3],default=None)
    photo_scenes = [scene for scene in timeline.scenes if scene.photo or window(scene)]
    if not photo_scenes:
        return problems
    probes = photo_scenes[:2] if len(photo_scenes) > 1 else photo_scenes[:1]
    for scene in probes:
        moment = round((scene.start + scene.end) / 2, 2)
        layer=window(scene)
        if layer:
            a,b=layer.get('time',[0,1]);t=(a+b)/2
            moment=scene.start+(scene.end-scene.start)*t
        target = work_dir / f"photo_probe_{scene.id}.png"
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{moment:.2f}",
             "-i", str(path), "-frames:v", "1", str(target)],
            capture_output=True, text=True, timeout=120,
        )
        if not target.exists():
            problems.append(f"{scene.id}: 无法抽取照片帧")
            continue
        with Image.open(target) as raw:
            image = raw.convert("L")
            width, height = image.size
            # Only the picture window matters: the caption slug and the masthead are
            # flat by design, and measuring them would hide a missing photo.
            box = (0, int(height * 0.10), width, int(height * 0.62))
            if layer:
                from .render.director import position
                x,y=position(layer,t,width/1600,height/900)
                box=(x,y,x+max(1,round(layer['box'][2]*width/1600)),y+max(1,round(layer['box'][3]*height/900)))
            stat = ImageStat.Stat(image.crop(box))
            if stat.stddev[0] < 6.0:
                problems.append(f"{scene.id}: 照片画面几乎纯色，图片可能未载入")
    return problems


def check(path: Path, timeline: Timeline, work_dir: Path, frames_dir: Path | None = None) -> VerifyReport:
    """Fails the job when geometry, tracks, duration floor or caption rendering is wrong."""
    data = probe(path)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    problems: list[str] = []
    width = int(video.get("width", 0)) if video else 0
    height = int(video.get("height", 0)) if video else 0
    aspect = timeline.aspect if timeline.aspect in ALLOWED else "9x16"
    if (width, height) not in ALLOWED[aspect]:
        problems.append(f"unexpected geometry {width}x{height} for {aspect}")
    if video is None:
        problems.append("missing video track")
    if audio is None:
        problems.append("missing audio track")
    duration = float(data.get("format", {}).get("duration", 0.0) or 0.0)
    if duration <= 0:
        problems.append("non-positive duration")
    if duration < MIN_DURATION - 0.5:
        problems.append(f"duration {duration:.1f}s is under the 3-minute floor")
    if duration + 0.5 < timeline.duration:
        problems.append(f"duration {duration:.2f}s shorter than timeline {timeline.duration:.2f}s")
    existing = sorted(frames_dir.glob("*.png")) if frames_dir else []
    samples = existing[:4] if existing else sample_frames(path, timeline, work_dir / f"frames_check_{aspect}")
    visible = sum(1 for sample in samples if caption_visible(sample, width, height))
    if samples and visible == 0:
        problems.append("captions were not detected in sampled frames")
    captions = sum(len(scene.captions) for scene in timeline.scenes)
    return VerifyReport(
        width=width, height=height, duration=round(duration, 2), has_audio=audio is not None,
        has_video=video is not None, captions_checked=captions, captions_visible=visible,
        size_bytes=path.stat().st_size, ok=not problems, problems=problems,
    )