"""Timeline building from measured audio: scene windows, caption chunks, SRT output."""
from __future__ import annotations

import re
from pathlib import Path

from .schemas import Caption, Storyboard, Timeline, TimelineScene

MIN_SCENE = 2.2
MAX_SCENE = 16.0
CHUNK_CHARS = 15


def split_caption(text: str) -> list[str]:
    """Splits narration into short caption lines at punctuation, then by length."""
    parts = [p.strip() for p in re.split(r"(?<=[，。！？；：、,])+", text) if p.strip()]
    chunks: list[str] = []
    for part in parts:
        while len(part) > CHUNK_CHARS + 4:
            cut = part.rfind("，", 0, CHUNK_CHARS + 4)
            cut = cut + 1 if cut > 4 else CHUNK_CHARS
            chunks.append(part[:cut])
            part = part[cut:]
        if part:
            chunks.append(part)
    return chunks or [text]


def distribute(chunks: list[str], start: float, duration: float) -> list[Caption]:
    """Allocates time by character share with a floor, so no caption flashes away."""
    weights = [max(1, len(c)) for c in chunks]
    total = sum(weights)
    captions: list[Caption] = []
    cursor = start
    for index, (chunk, weight) in enumerate(zip(chunks, weights)):
        share = duration * weight / total
        if index == len(chunks) - 1:
            share = start + duration - cursor
        captions.append(Caption(start=round(cursor, 2), end=round(cursor + share, 2), text=chunk))
        cursor += share
    return captions


def srt(captions: list[Caption]) -> str:
    def stamp(value: float) -> str:
        millis = int(round(value * 1000))
        hours, rem = divmod(millis, 3_600_000)
        minutes, rem = divmod(rem, 60_000)
        seconds, ms = divmod(rem, 1000)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"

    lines: list[str] = []
    for index, caption in enumerate(captions, start=1):
        lines.extend([str(index), f"{stamp(caption.start)} --> {stamp(caption.end)}", caption.text, ""])
    return "\n".join(lines)


def build(board: Storyboard, audio: dict[str, tuple[str, float]], voice: str,
          target: int, width: int, height: int, aspects: list[str] | None = None) -> Timeline:
    """Places scenes sequentially using real audio durations plus a small hold."""
    scenes: list[TimelineScene] = []
    cursor = 0.0
    for scene in board.scenes:
        path, measured = audio[scene.id]
        duration = min(MAX_SCENE, max(MIN_SCENE, measured + 0.35))
        scenes.append(TimelineScene(
            id=scene.id, layout=scene.layout, start=round(cursor, 2), end=round(cursor + duration, 2),
            audio=path, background="", captions=distribute(split_caption(scene.voiceover), cursor, duration),
            evidence_ids=scene.evidence_ids, keywords=scene.keywords,
            on_screen=scene.on_screen,
        ))
        cursor += duration
    total = round(cursor, 2)
    all_captions = [c for s in scenes for c in s.captions]
    return Timeline(
        width=width, height=height, duration=total, voice=voice, scenes=scenes,
        aspects=aspects or ["9x16", "16x9"], captions_srt="captions.srt",
    )


def total_narration(audio: dict[str, tuple[str, float]]) -> float:
    return sum(value[1] for value in audio.values())


def write(timeline: Timeline, work_dir: Path) -> list[Caption]:
    """Persists the timeline and its SRT; backgrounds are filled by the renderer."""
    all_captions = [c for s in timeline.scenes for c in s.captions]
    (work_dir / "timeline.json").write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
    (work_dir / "captions.srt").write_text(srt(all_captions), encoding="utf-8")
    return all_captions


def load(work_dir: Path) -> Timeline:
    return Timeline.model_validate_json((work_dir / "timeline.json").read_text(encoding="utf-8"))
