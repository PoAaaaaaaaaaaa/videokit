"""Stage orchestration: evidence → storyboard → voice → timeline → both aspects → verify."""

from __future__ import annotations

import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import evidence as evidence_stage
from . import prepared as prepared_stage
from . import sources as sources_stage
from . import storyboard as storyboard_stage
from . import timeline as timeline_stage
from . import verify as verify_stage
from .config import Settings
from .providers import tts as tts_provider
from .render import encode
from .schemas import MIN_DURATION, Brief, JobResult, Timeline, geometry

def _tts_workers(engine: str) -> int:
    if engine == "voxcpm":
        try:
            return max(1, min(6, int(os.environ.get("VIDEOKIT_TTS_WORKERS") or "2")))
        except ValueError:
            return 4
    return 3
# A short end card may bridge the last few seconds, but never the whole runtime.
MAX_END_CARD = 9.0
# Trailing stillness allowed inside one scene, on top of the 0.35s built-in hold.
MAX_DEAD_AIR = 0.75


def _job_dir(root: Path, brief: Brief) -> Path:
    return root / evidence_stage.job_id_for(brief.topic)


def _voice_audio(board, settings: Settings, work_dir: Path) -> dict[str, tuple[str, float]]:
    """Synthesises per-scene narration with bounded parallelism; identical text is cached."""
    cache = Path(settings.cache_dir) / "tts" if settings.cache_dir else work_dir / "cache" / "tts"
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, tuple[str, float]] = {}

    readings: dict[str, dict] = {}

    def job(scene):
        # The synthesiser is given the spoken form, never the written one, so a
        # name is read the way the caption spells it and a polyphone is pinned.
        path, duration, _hit, reading = tts_provider.synthesize(
            scene.voiceover, settings.tts_voice, cache, settings.tts_rate,
            extra_words=settings.pronunciations,
            engine=settings.tts_engine,
            options={"api_key": settings.fish_api_key, "model": settings.fish_model,
                     "reference": settings.fish_reference,
                     "ports_file": str(work_dir / ".voxcpm" / "ports.json"),
                     "repo_ports_file": str(Path.cwd() / ".voxcpm" / "ports.json"),
                     "strict_engine": os.environ.get("VIDEOKIT_STRICT_TTS", "1") == "1"},
        )
        return scene.id, path, duration, reading

    with ThreadPoolExecutor(max_workers=_tts_workers(settings.tts_engine)) as pool:
        for scene_id, path, duration, reading in pool.map(job, board.scenes):
            copied = audio_dir / f"{scene_id}.mp3"
            shutil.copyfile(path, copied)
            results[scene_id] = (str(copied.relative_to(work_dir)), duration)
            if reading.spoken != reading.written:
                readings[scene_id] = {
                    "spoken": reading.spoken,
                    "changes": [
                        {"written": reading.written[s.written_at:s.written_at + s.written_len],
                         "spoken": reading.spoken[s.spoken_at:s.spoken_at + s.spoken_len]}
                        for s in reading.spans
                    ],
                }
    if readings:
        (work_dir / "pronunciation.json").write_text(
            json.dumps(readings, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return results


def _variants(base: Timeline, brief: Brief) -> list[tuple[str, Timeline]]:
    return [(aspect, base.variant(aspect, brief.preview)) for aspect in brief.aspects]


def _cover_hero(board, work_dir: Path) -> Path | None:
    """The photo scene that best represents the cut, if the board has one.

    Large photos of concrete subjects make the strongest thumbnails; a hook or a
    closing card is never chosen, because the cover should show the subject rather
    than the argument about it.
    """
    for scene in board.scenes:
        visual = scene.visual
        if visual.kind != "photo" or not visual.file:
            continue
        candidate = work_dir / visual.file
        if not candidate.is_file():
            alt = work_dir / Path(visual.file).name
            candidate = alt if alt.is_file() else candidate
        if candidate.is_file():
            return candidate
    return None


def _close_to_minimum(plan: Timeline, board,
                      audio: dict[str, tuple[str, float]]) -> tuple[Timeline, list[str]]:
    """Bridges a short cut with an end card instead of freezing every scene.

    Earlier versions spread the deficit over all scenes, which gave every scene a
    long still tail: spoken words stop, the picture does not move, and the cut reads
    as padded. Dead air is now capped per scene, so the only legal way to reach three
    minutes is more script; a short board gets one end card and is reported.
    """
    notes: list[str] = []
    if plan.scenes:
        worst = max(scene.end - scene.start - audio[scene.id][1] for scene in plan.scenes)
        if worst > MAX_DEAD_AIR + 0.05:
            notes.append(f"dead air {worst:.1f}s in one scene (cap {MAX_DEAD_AIR:.1f}s)")
    # Leave a margin: the estimate used for the density check is a projection, and a
    # cut that lands two seconds short of the floor is rejected after paying for the
    # whole render. The end card bridges the gap up to its cap.
    if plan.duration >= MIN_DURATION + 2.0:
        return plan, notes
    deficit = MIN_DURATION - plan.duration
    if not plan.scenes:
        return plan, notes
    del board
    # Last scene holds a card for the remaining seconds, up to the end-card cap.
    card = min(MAX_END_CARD, deficit + 2.0)
    last = plan.scenes[-1]
    last.captions = _shift_captions(last.captions, last.start, (last.end - last.start) + card)
    last.end = round(last.end + card, 2)
    plan.duration = round(plan.duration + card, 2)
    remaining = round(MIN_DURATION + 1.0 - plan.duration, 2)
    if remaining > 0.05:
        notes.append(f"narration covers {plan.duration:.0f}s of the {MIN_DURATION}s floor; "
                     f"{remaining:.0f}s short")
    return plan, notes


def _atempo_chain(factor: float) -> str:
    parts: list[str] = []
    r = float(factor)
    while r > 2.0:
        parts.append("atempo=2.0")
        r /= 2.0
    while r < 0.5:
        parts.append("atempo=0.5")
        r /= 0.5
    parts.append(f"atempo={r:.5f}")
    return ",".join(parts)


def _pace_factor(durations: list[float], target: int) -> float:
    """Solve for playback speed with the same per-scene holds as timeline.build."""
    import math
    if not durations or not all(math.isfinite(d) and d > 0 for d in durations):
        return 1.0  # timeline.build reports the invalid scene
    goal = max(MIN_DURATION + 0.75, min(600, target))

    def projected(speed: float) -> float:
        return sum(max(timeline_stage.MIN_SCENE, d / speed + timeline_stage.SCENE_HOLD)
                   for d in durations)

    if abs(projected(1.0) - goal) <= max(2.0, goal * 0.015):
        return 1.0  # no extra generation loss for a cut already within a short tail
    lo, hi = 0.75, 1.32
    for _ in range(22):
        mid = (lo + hi) / 2
        if projected(mid) > goal:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2, 5)


def _auto_pace_audio(board, audio: dict[str, tuple[str, float]], target: int,
                     work_dir: Path) -> list[str]:
    """Adjust all scenes at one pitch-preserving speed or keep all originals."""
    import math
    import subprocess
    speed = _pace_factor([audio[s.id][1] for s in board.scenes], target)
    if speed == 1.0:
        return []
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    def convert(scene):
        src = work_dir / audio[scene.id][0]
        if not src.is_file():
            src = audio_dir / src.name
        dst = audio_dir / f"{scene.id}_paced.mp3"
        if not src.is_file() or src == dst:
            raise ValueError(f"{scene.id}: invalid pacing input")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
               "-filter:a", _atempo_chain(speed), "-ar", "44100", "-codec:a", "libmp3lame",
               "-b:a", "192k", str(dst)]
        subprocess.run(cmd, capture_output=True, timeout=120, check=True)
        dur = tts_provider.probe_duration(dst)
        if not math.isfinite(dur) or dur <= 0:
            raise ValueError(f"{scene.id}: invalid paced audio duration")
        return scene.id, (str(dst.relative_to(work_dir)), dur)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            adjusted = dict(pool.map(convert, board.scenes))
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
        note = f"auto-pace skipped, kept all original clips: {exc}"
    else:
        audio.update(adjusted)
        total = sum(max(timeline_stage.MIN_SCENE, dur + timeline_stage.SCENE_HOLD)
                    for _, dur in adjusted.values())
        note = f"narration speed {speed:.3f}x, measured cut {total:.1f}s (target {target}s)"
    print(f"[videokit] {note}", flush=True)
    return [note]


def _shift_captions(captions, start: float, length: float):
    """Re-spreads caption windows inside the new scene length, preserving order."""
    if not captions:
        return captions
    weights = [max(0.001, caption.end - caption.start) for caption in captions]
    total = sum(weights)
    cursor = start
    for caption, weight in zip(captions, weights):
        span = length * weight / total
        caption.start = round(cursor, 2)
        caption.end = round(cursor + span, 2)
        cursor += span
    return captions


def make(brief: Brief, root: Path, settings: Settings) -> JobResult:
    """Runs the full chain and returns one result covering every requested aspect."""
    started = time.time()
    work_dir = _job_dir(root, brief)
    work_dir.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}

    snapshot = work_dir / "evidence.json"
    prepared_board = None
    if brief.prepared:
        # Authored up front by the caller: search and writing already happened.
        prepared_dir = Path(brief.prepared)
        try:
            evidence, prepared_board = prepared_stage.load(prepared_dir)
        except prepared_stage.PreparedError as error:
            return JobResult(job_id=work_dir.name, status="needs_review", template=brief.template,
                             missing=[str(error)], error="prepared job is not usable")
        # Scene photos live beside the authored job, but rendering happens in the
        # output folder. Copy them across, or every photo scene would fall back to
        # type with a "photo not found" the writer cannot see until review.
        source_photos = (prepared_dir if prepared_dir.is_dir() else prepared_dir.parent) / "photo"
        if source_photos is not None and source_photos.is_dir():
            target_photos = work_dir / "photo"
            if prepared_board.scenes[0].layers:
                target_photos.mkdir(exist_ok=True)
                for name in {l['file'] for s in prepared_board.scenes for l in s.layers if 'file' in l}:
                    shutil.copyfile(source_photos / Path(name).name, work_dir / name)
            elif prepared_dir.is_dir():
                if target_photos.exists():
                    shutil.rmtree(target_photos)
                shutil.copytree(source_photos, target_photos)
        snapshot.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")
        timings["evidence"] = 0.0
    elif brief.fixture:
        source = Path(brief.fixture).resolve()
        if not source.is_file():
            return JobResult(job_id=work_dir.name, status="needs_review", template=brief.template,
                             missing=[f"fixture not found: {source}"], error="fixture evidence file is missing")
        shutil.copyfile(source, snapshot)
        evidence = evidence_stage.load(work_dir)
        timings["evidence"] = 0.0
    elif settings.offline and snapshot.exists():
        evidence = evidence_stage.load(work_dir)
        timings["evidence"] = 0.0
    else:
        stage_start = time.time()
        outcome = evidence_stage.collect(brief.topic, settings, work_dir)
        timings["evidence"] = round(time.time() - stage_start, 2)
        if outcome.missing:
            return JobResult(job_id=work_dir.name, status="needs_review", template=brief.template,
                             missing=outcome.missing, timings=timings,
                             error="insufficient evidence; refusing to publish an unsourced video")
        evidence = outcome.evidence
        snapshot.write_text(evidence.model_dump_json(indent=2), encoding="utf-8")

    stage_start = time.time()
    if prepared_board is not None:
        board = prepared_board
        (work_dir / "storyboard.json").write_text(board.model_dump_json(indent=2), encoding="utf-8")
        origin = "prepared"
    else:
        try:
            board, origin = storyboard_stage.bind(brief.topic, work_dir, settings, brief.duration)
        except storyboard_stage.StoryboardError as error:
            return JobResult(job_id=work_dir.name, status="needs_review", template=brief.template,
                             missing=[str(error)], timings=timings,
                             error="the script cannot reach a 3-minute cut")
    brief.template='director' if board.scenes[0].layers else 'explain-v1'
    if board.scenes[0].layers and brief.aspects!=['16x9']:
        brief.aspects=['16x9']
    timings["storyboard"] = round(time.time() - stage_start, 2)

    stage_start = time.time()
    audio = _voice_audio(board, settings, work_dir)
    pace_notes = _auto_pace_audio(board, audio, brief.duration, work_dir)
    timings["voice"] = round(time.time() - stage_start, 2)
    timings["auto_pace_notes"] = float(len(pace_notes))

    stage_start = time.time()
    width, height = geometry(brief.aspects[0], brief.preview)
    voice_label = f"{settings.tts_engine}:narrator" if settings.tts_engine == "voxcpm" else settings.tts_voice
    base = timeline_stage.build(board, audio, voice_label, brief.duration, width, height, brief.aspects)
    base, pacing_notes = _close_to_minimum(base, board, audio)
    timings["pacing_notes"] = float(len(pacing_notes))
    if base.duration < MIN_DURATION:
        return JobResult(
            job_id=work_dir.name, status="needs_review", template=brief.template,
            duration=base.duration, timings=timings,
            missing=[f"runtime {base.duration:.0f}s is under the 3-minute floor"],
            error="the cut is shorter than 3 minutes",
        )
    source_line = board.sources_line or "来源：见 sources.md"
    # Captions are a partition of the narration; refuse a cut where they are not.
    caption_problems = timeline_stage.check_verbatim(base, board)
    if caption_problems:
        return JobResult(
            job_id=work_dir.name, status="needs_review", template=brief.template,
            duration=base.duration, timings=timings,
            missing=caption_problems,
            error="subtitle text does not match the narration",
        )
    timeline_stage.write(base, work_dir)
    timings["timeline"] = round(time.time() - stage_start, 2)
    del origin

    stage_start = time.time()
    variants = _variants(base, brief)
    outputs = encode.render_all([(aspect, plan) for aspect, plan in variants], source_line,
                                work_dir / "audio", work_dir, brief.preview)
    timings["render"] = round(time.time() - stage_start, 2)

    stage_start = time.time()
    problems: list[str] = []
    reports = []
    for aspect, plan in variants:
        frames_dir = work_dir / f"frames_{aspect.replace(':', 'x')}"
        report = verify_stage.check(outputs[aspect], plan, work_dir, frames_dir)
        reports.append(report)
        problems.extend(f"{aspect}: {item}" for item in report.problems)
        # A photo scene that rendered as type is a wrong cut, not a warning.
        problems.extend(f"{aspect}: {item}" for item in verify_stage.photo_problems(outputs[aspect], plan, work_dir))
    timings["verify"] = round(time.time() - stage_start, 2)

    # Covers are built from the board, so they can only promise what the video says.
    # When the board has photos, the best one becomes a photographic cover: the
    # subject the cut actually shows beats a poster of type.
    cover_dir = work_dir / "covers"
    try:
        if board.scenes[0].layers:
            from .render.director import pieces,frame
            shot=next((s for s in board.scenes if s.poster is not None),board.scenes[0])
            t=shot.poster if shot.poster is not None else .5
            cover_dir.mkdir(exist_ok=True)
            frame(pieces(shot.bg,shot.layers,work_dir,(1280,720)),t).save(cover_dir/'cover_16x9_director.png')
        else:
            from .render import cover as cover_stage
            hook = board.scenes[0].on_screen if board.scenes else board.title
            takeaway = board.scenes[-1].on_screen if board.scenes else ""
            hero = _cover_hero(board, work_dir)
            for aspect in ("16x9", "3x4"):
                cover_stage.make_covers(board.title, hook, takeaway, cover_dir,
                                        kicker=("知识速览 · " + board.title.split("：")[0] if len(board.title.split("：")[0]) <= 20 else "知识速览"), aspect=aspect,
                                        hero=hero)
        timings["covers"] = 0.0
    except Exception as error:     # a cover must never fail the video
        timings["covers"] = -1.0
        problems.append(f"cover: {error}")

    sources_path = sources_stage.write(board, evidence, brief.template, work_dir)
    timings["total"] = round(time.time() - started, 2)
    ok = not problems
    result = JobResult(
        job_id=work_dir.name,
        topic=brief.topic,
        status="ok" if ok else "needs_review",
        video=str(outputs[variants[0][0]]) if ok else None,
        videos={aspect: str(outputs[aspect]) for aspect, _ in variants} if ok else {},
        sources=str(sources_path),
        template=brief.template,
        duration=base.duration,
        missing=[f"verification: {item}" for item in problems],
        evidence=len(evidence.items),
        scenes=len(board.scenes),
        timings=timings,
        verify=reports[0] if reports else None,
        error=None if ok else "rendered file failed acceptance checks",
    )
    (work_dir / "result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def render_existing(work_dir: Path, preview: bool = False) -> JobResult:
    """Re-renders from saved timeline and local audio in every saved aspect; no network."""
    started = time.time()
    base = timeline_stage.load(work_dir)
    board = storyboard_stage.load(work_dir)
    evidence = evidence_stage.load(work_dir)
    missing = [scene.id for scene in base.scenes if not (work_dir / scene.audio).exists()]
    if missing:
        return JobResult(job_id=work_dir.name, status="needs_review", template=base.template,
                         missing=[f"missing local audio for {item}" for item in missing],
                         error="saved timeline references audio that is not on disk")
    aspects = base.aspects or [base.aspect]
    variants = [(aspect, base.variant(aspect, preview)) for aspect in aspects]
    outputs = encode.render_all(variants, board.sources_line or "来源：见 sources.md",
                                work_dir / "audio", work_dir, preview)
    problems: list[str] = []
    first_report = None
    for aspect, plan in variants:
        frames_dir = work_dir / f"frames_{aspect.replace(':', 'x')}"
        report = verify_stage.check(outputs[aspect], plan, work_dir, frames_dir)
        first_report = first_report or report
        problems.extend(f"{aspect}: {item}" for item in report.problems)
        problems.extend(f"{aspect}: {item}" for item in verify_stage.photo_problems(outputs[aspect], plan, work_dir))
    result = JobResult(
        job_id=work_dir.name, topic=board.title, status="ok" if not problems else "needs_review",
        video=str(outputs[aspects[0]]) if not problems else None,
        videos={aspect: str(outputs[aspect]) for aspect in aspects} if not problems else {},
        sources=str(work_dir / "sources.md"), template=base.template, duration=base.duration,
        missing=[f"verification: {item}" for item in problems],
        evidence=len(evidence.items), scenes=len(base.scenes),
        timings={"render": round(time.time() - started, 2)}, verify=first_report,
        error=None if not problems else "rendered file failed acceptance checks",
    )
    (work_dir / "result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def load_result(work_dir: Path) -> JobResult:
    return JobResult.model_validate(json.loads((work_dir / "result.json").read_text(encoding="utf-8")))