"""Prepared jobs: the assistant authors evidence and storyboard up front.

Rendering then only synthesises speech and encodes frames, so a build never waits
on search or an LLM inside CI. Every claim still has to name a real evidence id.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import DEFAULT_TTS_RATE
from . import terms
from .schemas import (MAX_SCENES, MIN_DURATION, MIN_SCENES, PHOTO_MOTIONS, Evidence, EvidenceItem,
                      Scene, Storyboard, Visual)

# The typographic compositions, the photographic ones, and every legacy name so an
# old board keeps working.
STYLES = ("statement", "contrast", "list", "quote", "stat")
PHOTO_LAYOUTS = ("photo_full", "photo_split", "photo_plate")
LEGACY = ("magazine", "card", "immersive", "split", "kinetic",
          "echo", "banner", "chapter", "press", "glow")
ALLOWED = set(STYLES) | set(PHOTO_LAYOUTS) | set(LEGACY) | {"hook", "summary", "cover", "closing"}
TRANSITIONS = ("cut", "dissolve", "push_left", "push_up")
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


def parse_visual(raw: object, index: int, base_dir: Path | None = None) -> Visual:
    """Validates the visual block; a photo must name an existing, decodable file."""
    if not isinstance(raw, dict):
        return Visual(kind="builtin_diagram", key="card")
    kind = str(raw.get("kind") or "builtin_diagram")
    if kind not in ("builtin_diagram", "photo"):
        raise PreparedError(f"scene #{index} has an unsupported visual kind '{kind}'")
    labels = [str(label)[:10] for label in (raw.get("labels") or [])][:4]
    if kind != "photo":
        return Visual(kind="builtin_diagram", key=str(raw.get("key") or "card")[:24], labels=labels)
    file = str(raw.get("file") or "").strip()
    if not file:
        raise PreparedError(f"scene #{index} is a photo scene but visual.file is empty")
    if file.startswith("/") or ".." in Path(file).parts:
        raise PreparedError(f"scene #{index} visual.file must be a path inside the job folder: {file}")
    if base_dir is not None:
        candidate = Path(base_dir) / file
        if not candidate.is_file():
            raise PreparedError(f"scene #{index} photo file is missing: {file}")
        try:
            from PIL import Image
            with Image.open(candidate) as handle:
                handle.verify()
        except Exception as error:  # noqa: BLE001
            raise PreparedError(f"scene #{index} photo file is unreadable: {file} ({error})") from error
    focus_raw = raw.get("focus")
    focus: list[float] | None = None
    if isinstance(focus_raw, (list, tuple)) and len(focus_raw) == 2:
        try:
            fx, fy = float(focus_raw[0]), float(focus_raw[1])
            focus = [min(1.0, max(0.0, fx)), min(1.0, max(0.0, fy))]
        except (TypeError, ValueError):
            focus = None
    motion = str(raw.get("motion") or "zoom_in")
    if motion not in PHOTO_MOTIONS:
        motion = "zoom_in"
    url = str(raw.get("url") or "").strip() or None
    if url and not url.startswith("http"):
        url = None
    return Visual(kind="photo", key="photo", labels=labels,
                  file=file[:200], url=(url[:400] if url else None),
                  source=str(raw.get("source") or "")[:60] or None,
                  credit=str(raw.get("credit") or "")[:120] or None,
                  label=str(raw.get("label") or "")[:60] or None,
                  focus=focus, motion=motion)


def parse_scenes(raw: object, evidence: Evidence, base_dir: Path | None = None) -> Storyboard:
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
                f"use cover, {', '.join(STYLES)}, or closing"
            )
        voiceover = str(entry.get("voiceover") or "").strip()
        if len(voiceover) > 120 or len(str(entry.get("on_screen") or voiceover).strip()) > 40:
            raise PreparedError(f"scene #{index}: voiceover >120 or on_screen >40; refusing truncation")
        words = entry.get("keywords") or []
        if len(words) > 4 or any(len(str(w)) > 8 for w in words):
            raise PreparedError(f"scene #{index}: at most four keywords of eight characters")
        if len(voiceover) < 4:
            raise PreparedError(f"scene #{index} needs a voiceover")
        evidence_ids = [str(value) for value in (entry.get("evidence_ids") or [])]
        unknown = [value for value in evidence_ids if value not in known]
        if unknown:
            raise PreparedError(f"scene #{index} cites unknown evidence: {', '.join(unknown)}")
        # The end card states the takeaway and its sources; it introduces no new claim,
        # so it is the one scene that does not need its own citation.
        if layout not in ("summary", "closing") and not evidence_ids:
            raise PreparedError(f"scene #{index} ({layout}) must cite at least one evidence id")
        visual = parse_visual(entry.get("visual"), index, base_dir)
        if layout in PHOTO_LAYOUTS and visual.kind != "photo":
            raise PreparedError(
                f"scene #{index} uses '{layout}' but has no photo visual; "
                "set visual.kind=photo with a file, or pick a typographic layout"
            )
        if visual.kind == "photo" and layout not in PHOTO_LAYOUTS and layout not in ("summary", "closing"):
            raise PreparedError(
                f"scene #{index} has a photo visual but layout '{layout}'; "
                f"photo scenes use: {', '.join(PHOTO_LAYOUTS)}"
            )
        keywords = [str(word)[:8] for word in (entry.get("keywords") or [])][:4]
        transition = str(entry.get("transition") or "").strip()
        if transition not in TRANSITIONS:
            transition = "dissolve" if visual.kind == "photo" else "cut"
        scenes.append(Scene(
            id=f"s{index:02d}",
            layout=layout,
            voiceover=voiceover[:120],
            on_screen=str(entry.get("on_screen") or voiceover)[:40],
            visual=visual,
            evidence_ids=evidence_ids,
            keywords=keywords,
            transition=transition,
        ))
    if not MIN_SCENES <= len(scenes) <= MAX_SCENES:
        raise PreparedError(
            f"a 3-minute cut needs {MIN_SCENES}-{MAX_SCENES} scenes, got {len(scenes)}"
        )
    if scenes[0].layout not in ("cover", "hook"):
        raise PreparedError("the first scene must use layout 'cover' (or the legacy 'hook')")
    if scenes[-1].layout not in ("closing", "summary"):
        raise PreparedError("the last scene must use layout 'closing' (or the legacy 'summary')")
    # Terminology: a proper noun must keep its original spelling. "超微半导体" in a
    # script whose subject is AMD makes the narrator say one thing while the caption
    # shows another, which is the exact complaint this check exists to prevent.
    rows = [{"voiceover": scene.voiceover, "on_screen": scene.on_screen,
             "keywords": list(scene.keywords)} for scene in scenes]
    _locked, term_problems = terms.audit_board(rows)
    if term_problems:
        raise PreparedError("; ".join(term_problems[:4]))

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
            board = parse_scenes(_field(payload, "scenes"), evidence, base_dir=directory)
            board.title = str(payload.get("topic") or board.title)[:60]
            check_density(board, int(payload.get("duration", MIN_DURATION)))
            return evidence, board
    evidence_path = directory / "evidence.json"
    storyboard_path = directory / "storyboard.json"
    if evidence_path.is_file() and storyboard_path.is_file():
        evidence = Evidence.model_validate_json(evidence_path.read_text(encoding="utf-8"))
        board = Storyboard.model_validate_json(storyboard_path.read_text(encoding="utf-8"))
        known = {item.id for item in evidence.items}
        for number, scene in enumerate(board.scenes, start=1):
            visual = parse_visual(scene.visual.model_dump(), number, base_dir=directory)
            scene.visual = visual
            if scene.layout in PHOTO_LAYOUTS and visual.kind != "photo":
                raise PreparedError(f"scene #{number} uses '{scene.layout}' but has no photo visual")
            if visual.kind == "photo" and scene.layout not in PHOTO_LAYOUTS and scene.layout not in ("summary", "closing"):
                raise PreparedError(f"scene #{number} has a photo visual but layout '{scene.layout}'")
        for scene in board.scenes:
            unknown = [value for value in scene.evidence_ids if value not in known]
            if unknown:
                raise PreparedError(f"{scene.id} cites unknown evidence: {', '.join(unknown)}")
            if scene.layout not in ("summary", "closing") and not scene.evidence_ids:
                raise PreparedError(f"{scene.id} must cite at least one evidence id")
        if len(board.scenes) < MIN_SCENES:
            raise PreparedError(f"a 3-minute cut needs at least {MIN_SCENES} scenes")
        check_density(board)
        if not board.sources_line:
            board.sources_line = "信息来源：" + "、".join(item.site for item in evidence.items[:3])
        return evidence, board
    raise PreparedError(f"no prepared job found in {directory}; expected job.json or evidence.json + storyboard.json")