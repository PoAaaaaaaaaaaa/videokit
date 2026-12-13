"""Prepared jobs: the assistant authors evidence and storyboard up front.

Rendering then only synthesises speech and encodes frames, so a build never waits
on search or an LLM inside CI. Every claim still has to name a real evidence id.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import DEFAULT_TTS_RATE
from .schemas import (MAX_SCENES, MIN_DURATION, MIN_SCENES, Evidence, EvidenceItem, Scene,
                      Storyboard, Visual)

STYLES = ("magazine", "card", "immersive", "split", "kinetic",
          "echo", "banner", "chapter", "press", "glow")
ALLOWED = set(STYLES) | {"hook", "summary"}
MIN_QUOTE = 10
# Measured Mandarin pace at 1.0x; narration is synthesised at DEFAULT_TTS_RATE.
CHARS_PER_SECOND = 4.6 * DEFAULT_TTS_RATE
# A cut whose narration cannot fill 90% of its runtime reads as padded: every scene
# would end with silent, motionless frames. Refuse it and say how much script is
# missing, instead of stretching stills to reach three minutes.
MIN_FILL = 0.90


class PreparedError(RuntimeError):
    """Raised when a prepared job is missing, malformed, or unbound to evidence."""


def _field(payload: dict, name: str) -> object:
    if name not in payload:
        raise PreparedError(f"prepared job is missing '{name}'")
    return payload[name]


def parse_evidence(raw: object) -> Evidence:
    """Builds evidence records, rejecting blank urls or quotes instead of patching them."""
    if not isinstance(raw, list) or not raw:
        raise PreparedError("evidence must be a non-empty list")
    items: list[EvidenceItem] = []
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise PreparedError(f"evidence #{index} must be an object")
        url = str(entry.get("url") or "").strip()
        quote = str(entry.get("quote") or "").strip()
        if not url.startswith("http"):
            raise PreparedError(f"evidence #{index} needs an absolute http(s) url")
        if len(quote) < MIN_QUOTE:
            raise PreparedError(f"evidence #{index} quote is too short to support a claim")
        items.append(EvidenceItem(
            id=str(entry.get("id") or f"ev_{index:02d}"),
            title=str(entry.get("title") or url)[:120],
            url=url,
            site=str(entry.get("site") or url.split("/")[2])[:60],
            published=str(entry["published"])[:32] if entry.get("published") else None,
            fetched_at=str(entry.get("fetched_at") or "unspecified"),
            quote=quote[:400],
            first_party=bool(entry.get("first_party", False)),
        ))
    return Evidence(items=items)


def parse_scenes(raw: object, evidence: Evidence) -> Storyboard:
    """Validates layouts, ids and evidence bindings; unknown ids are a hard error here."""
    if not isinstance(raw, list):
        raise PreparedError("scenes must be a list")
    known = {item.id for item in evidence.items}
    scenes: list[Scene] = []
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise PreparedError(f"scene #{index} must be an object")
        layout = str(entry.get("layout") or "card")
        if layout == "points":
            layout = "card"
        if layout == "diagram":
            layout = "card"
        if layout not in ALLOWED:
            raise PreparedError(
                f"scene #{index} has an unsupported layout '{layout}'; "
                f"use hook, {', '.join(STYLES)}, or summary"
            )
        voiceover = str(entry.get("voiceover") or "").strip()
        if len(voiceover) < 4:
            raise PreparedError(f"scene #{index} needs a voiceover")
        evidence_ids = [str(value) for value in (entry.get("evidence_ids") or [])]
        unknown = [value for value in evidence_ids if value not in known]
        if unknown:
            raise PreparedError(f"scene #{index} cites unknown evidence: {', '.join(unknown)}")
        if layout != "summary" and not evidence_ids:
            raise PreparedError(f"scene #{index} ({layout}) must cite at least one evidence id")
        visual_raw = entry.get("visual") if isinstance(entry.get("visual"), dict) else {}
        labels = [str(label)[:10] for label in (visual_raw.get("labels") or [])][:4]
        keywords = [str(word)[:8] for word in (entry.get("keywords") or [])][:4]
        scenes.append(Scene(
            id=f"s{index:02d}",
            layout=layout,
            voiceover=voiceover[:120],
            on_screen=str(entry.get("on_screen") or voiceover)[:40],
            visual=Visual(kind="builtin_diagram", key=str(visual_raw.get("key") or layout)[:24], labels=labels),
            evidence_ids=evidence_ids,
            keywords=keywords,
        ))
    if not MIN_SCENES <= len(scenes) <= MAX_SCENES:
        raise PreparedError(
            f"a 3-minute cut needs {MIN_SCENES}-{MAX_SCENES} scenes, got {len(scenes)}"
        )
    if scenes[0].layout != "hook":
        raise PreparedError("the first scene must use layout 'hook'")
    if scenes[-1].layout != "summary":
        raise PreparedError("the last scene must use layout 'summary'")
    title = str(evidence.items[0].title or "知识速览")[:60]
    board = Storyboard(title=title, scenes=scenes)
    board.sources_line = "信息来源：" + "、".join(item.site for item in evidence.items[:3])
    return board


def narration_seconds(board: Storyboard) -> float:
    """Spoken length at the narration rate, plus the small hold each scene needs."""
    return sum(len(scene.voiceover) / CHARS_PER_SECOND + 0.35 for scene in board.scenes)


def check_density(board: Storyboard, duration: int = MIN_DURATION) -> None:
    """Rejects a board whose narration leaves most of the runtime silent."""
    spoken = narration_seconds(board)
    if spoken >= duration * MIN_FILL:
        return
    chars = sum(len(scene.voiceover) for scene in board.scenes)
    needed = int(duration * MIN_FILL * CHARS_PER_SECOND) - chars
    per_scene = max(1, (needed + len(board.scenes) - 1) // max(1, len(board.scenes)))
    raise PreparedError(
        f"narration covers only {spoken:.0f}s of {duration}s: {chars} characters given, "
        f"{needed} more needed (about {per_scene} per scene). "
        "A padded cut is not accepted; write denser narration or add scenes."
    )


def load(directory: Path) -> tuple[Evidence, Storyboard]:
    """Reads evidence.json + storyboard.json, or one combined job.json, from a directory."""
    directory = Path(directory)
    if directory.is_file():
        payload = json.loads(directory.read_text(encoding="utf-8"))
        evidence = parse_evidence(_field(payload, "evidence"))
        board = parse_scenes(_field(payload, "scenes"), evidence)
        board.title = str(payload.get("topic") or board.title)[:60]
        check_density(board, int(payload.get("duration", MIN_DURATION)))
        return evidence, board
    for name in ("job.json", "script.json"):
        candidate = directory / name
        if candidate.is_file():
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            evidence = parse_evidence(_field(payload, "evidence"))
            board = parse_scenes(_field(payload, "scenes"), evidence)
            board.title = str(payload.get("topic") or board.title)[:60]
            check_density(board, int(payload.get("duration", MIN_DURATION)))
            return evidence, board
    evidence_path = directory / "evidence.json"
    storyboard_path = directory / "storyboard.json"
    if evidence_path.is_file() and storyboard_path.is_file():
        evidence = Evidence.model_validate_json(evidence_path.read_text(encoding="utf-8"))
        board = Storyboard.model_validate_json(storyboard_path.read_text(encoding="utf-8"))
        known = {item.id for item in evidence.items}
        for scene in board.scenes:
            unknown = [value for value in scene.evidence_ids if value not in known]
            if unknown:
                raise PreparedError(f"{scene.id} cites unknown evidence: {', '.join(unknown)}")
            if scene.layout != "summary" and not scene.evidence_ids:
                raise PreparedError(f"{scene.id} must cite at least one evidence id")
        if len(board.scenes) < MIN_SCENES:
            raise PreparedError(f"a 3-minute cut needs at least {MIN_SCENES} scenes")
        check_density(board)
        if not board.sources_line:
            board.sources_line = "信息来源：" + "、".join(item.site for item in evidence.items[:3])
        return evidence, board
    raise PreparedError(f"no prepared job found in {directory}; expected job.json or evidence.json + storyboard.json")