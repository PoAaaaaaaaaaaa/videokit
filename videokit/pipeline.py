"""Stage orchestration: evidence → storyboard → voice → timeline → both aspects → verify."""

from __future__ import annotations

import json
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

MAX_TTS_WORKERS = 4
# A short end card may bridge the last few seconds, but never the whole runtime.
MAX_END_CARD = 9.0


def _job_dir(root: Path, brief: Brief) -> Path:
    return root / evidence_stage.job_id_for(brief.topic)


def _voice_audio(board, settings: Settings, work_dir: Path) -> dict[str, tuple[str, float]]:
    """Synthesises per-scene narration with bounded parallelism; identical text is cached."""
    cache = Path(settings.cache_dir) / "tts" if settings.cache_dir else work_dir / "cache" / "tts"
    audio_dir = work_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, tuple[str, float]] = {}

    def job(scene):
        path, duration, _hit = tts_provider.synthesize(scene.voiceover, settings.tts_voice, cache)
        return scene.id, path, duration

    with ThreadPoolExecutor(max_workers=MAX_TTS_WORKERS) as pool:
        for scene_id, path, duration in pool.map(job, board.scenes):
            copied = audio_dir / f"{scene_id}.mp3"
            shutil.copyfile(path, copied)
            results[scene_id] = (str(copied.relative_to(work_dir)), duration)
    return results


def _variants(base: Timeline, brief: Brief) -> list[tuple[str, Timeline]]:
    return [(aspect, base.variant(aspect, brief.preview)) for aspect in brief.aspects]


def _pad_to_minimum(plan: Timeline, board) -> Timeline:
    """Stretches scene holds (not audio speed) so the cut clears the 3-minute floor.

    Extra time is spread over the longest scenes as breathing room, which reads as
    deliberate pacing rather than a stalled video. Audio is padded by the encoder.
    """
    if plan.duration >= MIN_DURATION or not plan.scenes:
        return plan
    deficit = MIN_DURATION - plan.duration
    weights = [max(0.001, scene.end - scene.start) for scene in plan.scenes]
    total = sum(weights)
    cursor = 0.0
    for scene, weight in zip(plan.scenes, weights):
        length = (scene.end - scene.start) + deficit * weight / total
        scene.captions = _shift_captions(scene.captions, cursor, length)
        scene.start = round(cursor, 2)
        scene.end = round(cursor + length, 2)
        cursor += length
    plan.duration = round(cursor, 2)
    del board
    return plan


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
        try:
            evidence, prepared_board = prepared_stage.load(Path(brief.prepared))
        except prepared_stage.PreparedError as error:
            return JobResult(job_id=work_dir.name, status="needs_review", template=brief.template,
                             missing=[str(error)], error="prepared job is not usable")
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
    timings["storyboard"] = round(time.time() - stage_start, 2)

    stage_start = time.time()
    audio = _voice_audio(board, settings, work_dir)
    timings["voice"] = round(time.time() - stage_start, 2)

    stage_start = time.time()
    width, height = geometry(brief.aspects[0], brief.preview)
    base = timeline_stage.build(board, audio, settings.tts_voice, brief.duration, width, height, brief.aspects)
    base = _pad_to_minimum(base, board)
    if base.duration < MIN_DURATION - 0.5:
        return JobResult(
            job_id=work_dir.name, status="needs_review", template=brief.template,
            duration=base.duration, timings=timings,
            missing=[f"runtime {base.duration:.0f}s is under the 3-minute floor"],
            error="the cut is shorter than 3 minutes",
        )
    source_line = board.sources_line or "来源：见 sources.md"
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
    timings["verify"] = round(time.time() - stage_start, 2)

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