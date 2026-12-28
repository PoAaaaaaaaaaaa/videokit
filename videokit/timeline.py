"""Timeline from measured audio: scene windows, verbatim captions, SRT output.

Captions are built here and nowhere else. The rule is absolute: the caption text
for a scene is a partition of that scene's narration. Concatenating a scene's
caption lines reproduces the narration character for character, so the viewer can
never read less than the narrator says.

Timing comes from the measured audio. Each scene's narration is synthesised
once; its real duration is known, so the scene window is that duration plus a
small hold. Caption lines are distributed inside the window by their share of
the spoken characters, which is the best estimate available without per-word
engine timings, and it never depends on the visual layout.
"""
from __future__ import annotations

import re
import math
from pathlib import Path

from .captions import Line, split_verbatim, srt_time, verify
from .schemas import Caption, Storyboard, Timeline, TimelineScene

MIN_SCENE = 2.2
MAX_SCENE = 16.0  # pacing advice only; never cap measured audio
# Small hold after the voice stops, so a scene does not cut on the last syllable.
SCENE_HOLD = 0.35


def split_caption(text: str, limit: int | None = None) -> list[str]:
    """Caption lines for `text`, guaranteed to reconstruct it exactly."""
    return [line.text for line in split_verbatim(text, limit)]


def _as_lines(items) -> list[Line]:
    """Accepts either caption Lines or plain strings, so both call styles work."""
    rows: list[Line] = []
    for item in items:
        if isinstance(item, Line):
            rows.append(item)
        else:
            text = str(item)
            rows.append(Line(text=text, written_at=0, written_len=len(text)))
    return rows


def distribute(lines, start: float, duration: float) -> list[Caption]:
    """Allocates time by character share, then corrects the last line to the window.

    A line never gets less than 0.45s: a caption that flashes for two frames reads
    as a glitch, and the only place that time can come from is the neighbouring
    lines, which are long enough to give it up.
    """
    lines = _as_lines(lines)
    if not lines:
        return []
    weights = [max(1, line.written_len) for line in lines]
    total = sum(weights)
    raw = [duration * weight / total for weight in weights]
    floor = 0.45 if duration >= 0.45 * len(lines) else duration / max(1, len(lines))
    for _ in range(3):
        short = [index for index, span in enumerate(raw) if span < floor]
        if not short:
            break
        spare = sum(floor - raw[index] for index in short)
        donors = [index for index, span in enumerate(raw) if span > floor + 0.1]
        if not donors:
            break
        pool = sum(raw[index] - floor for index in donors)
        for index in short:
            raw[index] = floor
        for index in donors:
            raw[index] -= spare * (raw[index] - floor) / pool if pool else 0
    captions: list[Caption] = []
    cursor = start
    for index, (line, span) in enumerate(zip(lines, raw)):
        end = start + duration if index == len(lines) - 1 else cursor + span
        captions.append(Caption(start=round(cursor, 2), end=round(end, 2), text=line.text))
        cursor = end
    return captions


def captions_for(text: str, start: float, duration: float, limit: int | None = None) -> list[Caption]:
    """The one entry point: narration in, verified captions out."""
    lines = split_verbatim(text, limit) if limit else split_verbatim(text)
    verify(lines, text)
    return distribute(lines, start, duration)


def srt(captions: list[Caption]) -> str:
    """SRT body; times are already absolute, so this stays a pure format change."""
    rows: list[str] = []
    for index, caption in enumerate(captions, start=1):
        rows.extend([str(index), f"{srt_time(caption.start)} --> {srt_time(caption.end)}",
                     caption.text, ""])
    return "\n".join(rows)


def build(board: Storyboard, audio: dict[str, tuple[str, float]], voice: str,
          target: int, width: int, height: int, aspects: list[str] | None = None,
          line_limit: int | None = None) -> Timeline:
    """Places scenes sequentially using real audio durations plus a small hold."""
    scenes: list[TimelineScene] = []
    cursor = 0.0
    for scene in board.scenes:
        path, measured = audio[scene.id]
        if not math.isfinite(measured) or measured <= 0:
            raise ValueError(f"{scene.id}: invalid narration duration {measured}")
        duration = max(MIN_SCENE, measured + SCENE_HOLD)
        captions = captions_for(scene.voiceover, cursor, duration, line_limit)
        visual = scene.visual
        photo = visual.file if visual.kind == "photo" and visual.file else ""
        focus = visual.focus if visual.focus and len(visual.focus) == 2 else [0.5, 0.45]
        credit = " · ".join(part for part in (visual.source, visual.credit) if part)[:120]
        scenes.append(TimelineScene(
            id=scene.id, layout=scene.layout, start=round(cursor, 2),
            end=round(cursor + duration, 2), audio=path, background="",
            captions=captions, evidence_ids=scene.evidence_ids, keywords=scene.keywords,
            on_screen=scene.on_screen, bg=scene.bg, layers=scene.layers, poster=scene.poster,
            photo=photo, photo_clean=visual.clean, photo_label=visual.label or "", photo_credit=credit,
            photo_focus=[float(focus[0]), float(focus[1])],
            photo_motion=visual.motion or "zoom_in",
            transition=(scene.transition or ("dissolve" if photo else "cut")),
        ))
        cursor += duration
    total = round(cursor, 2)
    return Timeline(
        template="director" if board.scenes[0].layers else "explain-v1",
        width=width, height=height, duration=total, voice=voice, scenes=scenes,
        aspects=aspects or ["16x9"], captions_srt="captions.srt",
    )


def total_narration(audio: dict[str, tuple[str, float]]) -> float:
    return sum(value[1] for value in audio.values())


def all_captions(timeline: Timeline) -> list[Caption]:
    return [caption for scene in timeline.scenes for caption in scene.captions]


def check_verbatim(timeline: Timeline, board: Storyboard) -> list[str]:
    """Fails when any scene's captions do not reconstruct its narration."""
    problems: list[str] = []
    for scene, source in zip(timeline.scenes, board.scenes):
        joined = "".join(caption.text for caption in scene.captions)
        expected = re.sub(r"\s+", " ", source.voiceover or "").strip()
        if joined != expected:
            missing = len(expected) - len(joined)
            problems.append(
                f"{scene.id}: 字幕比旁白少了 {max(0, missing)} 字"
                if len(joined) < len(expected) else f"{scene.id}: 字幕与旁白不一致"
            )
    return problems


def write(timeline: Timeline, work_dir: Path) -> list[Caption]:
    """Persists the timeline and its SRT; backgrounds are filled by the renderer."""
    captions = all_captions(timeline)
    (work_dir / "timeline.json").write_text(timeline.model_dump_json(indent=2), encoding="utf-8")
    (work_dir / "captions.srt").write_text(srt(captions), encoding="utf-8")
    return captions


def load(work_dir: Path) -> Timeline:
    return Timeline.model_validate_json((work_dir / "timeline.json").read_text(encoding="utf-8"))