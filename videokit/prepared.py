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
# A cut whose narration cannot fill 78% of its runtime reads as padded: every scene
# would end with silent, motionless frames. Refuse it and say how much script is
# missing, instead of stretching stills to reach three minutes.
MIN_FILL = 0.78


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
    kind = str(raw.get("kind") or ("photo" if raw.get("file") else "builtin_diagram"))
    aliases = {"image": "photo", "picture": "photo", "img": "photo", "diagram": "builtin_diagram",
               "text": "builtin_diagram", "none": "builtin_diagram", "": "builtin_diagram"}
    kind = aliases.get(kind.strip().lower(), kind.strip().lower())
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
    # Ledger written by photo_place: `photo/_ledger.json` maps file -> full metadata.
    ledger: dict = {}
    if base_dir is not None:
        ledger_file = Path(base_dir) / "photo" / "_ledger.json"
        if ledger_file.is_file():
            try:
                data = json.loads(ledger_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    ledger = data.get(file) or data.get(Path(file).name) or {}
            except Exception:
                ledger = {}
    if isinstance(ledger, dict):
        raw = {**{k: ledger[k] for k in ("url", "source", "credit", "label", "license", "query",
                                       "focus", "motion", "clean") if k in ledger},
               **{k: v for k, v in raw.items() if v not in (None, "", [])}}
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
    if url and not url.startswith(("https://", "http://")):
        url = None
    source = str(raw.get("source") or "")[:60] or None
    credit = str(raw.get("credit") or "")[:120] or None
    label = str(raw.get("label") or "")[:60] or None
    query = str(raw.get("query") or "")[:120] or None
    lic = str(raw.get("license") or "")[:240] or None
    if not source and url:
        source = url.split("/")[2].removeprefix("www.")[:60]
    return Visual(kind="photo", key="photo", labels=labels,
                  file=file[:200], url=(url[:400] if url else None),
                  source=source, credit=credit, label=label, query=query,
                  license=lic, clean=raw.get('clean') is True, focus=focus, motion=motion)


def _art(entry, index, root, checked):
    from .render.director import validate
    import re
    bg = entry.get('bg', '#101418')
    layers = entry.get('layers')
    poster = entry.get('poster')
    try:
        if entry.get('layout') not in (None,'','canvas') or (entry.get('visual') or {}).get('file'):
            raise ValueError('do not mix layout or visual.file with layers')
        if entry.get('transition','cut') not in TRANSITIONS:
            raise ValueError('invalid transition')
        validate(bg, layers, poster)
        for j,l in enumerate(layers,1):
            if 'file' not in l:
                continue
            file=l['file']
            if root is not None and not (root/file).resolve().is_relative_to(root.resolve()):
                raise ValueError(f'layer {j}: photo outside job')
            if file not in checked:
                # Read the ledger once per asset. Never reuse scene-specific overrides.
                checked[file]=parse_visual({'file':file},index,root)
            for key in ('license','label','credit','source','url','query','focus'):
                if not l.get(key) and getattr(checked[file],key):
                    l[key]=getattr(checked[file],key)
            lic=(l.get('license') or '').strip()
            if not lic or re.search('未知|不明|待查|未核实|^待定$|^unknown$|^N/A$',lic,re.I):
                raise ValueError(f'layer {j}: photo license required')
        validate(bg,layers,poster)
    except (ValueError,TypeError,AttributeError) as error:
        raise PreparedError(f'scene #{index}: {error}') from error
    return dict(layers=layers,bg=bg,poster=poster)


def parse_scenes(raw: object, evidence: Evidence, base_dir: Path | None = None) -> Storyboard:
    """Validates layouts, ids and evidence bindings; unknown ids are a hard error here."""
    if not isinstance(raw, list):
        raise PreparedError("scenes must be a list")
    known = {item.id for item in evidence.items}
    free = any(isinstance(s,dict) and (s.get('layers') is not None or s.get('layout')=='canvas') for s in raw)
    checked = {}
    scenes: list[Scene] = []
    for index, entry in enumerate(raw, start=1):
        if not isinstance(entry, dict):
            raise PreparedError(f"scene #{index} must be an object")
        if free:
            art=_art(entry,index,base_dir,checked)
            v=str(entry.get('voiceover') or '').strip()
            ids=entry.get('evidence_ids')
            if not isinstance(ids,list) or not ids or any(not isinstance(k,str) or k not in known for k in ids):
                raise PreparedError(f'scene #{index}: missing or unknown evidence')
            if not 4<=len(v)<=120:
                raise PreparedError(f'scene #{index}: voiceover needs 4–120 characters')
            label=next((l['text'] for l in art['layers'] if len(l.get('text','').strip())>=2),v)
            scenes.append(Scene(id=f's{index:02d}',layout='canvas',voiceover=v,evidence_ids=ids,
                                on_screen=label.strip()[:40],transition=entry.get('transition','cut'),**art))
            continue
        raw_layout = str(entry.get("layout") or "statement").strip().lower()
        layout_aliases = {
            "points": "list", "card": "statement", "magazine": "statement",
            "diagram": "statement", "text": "statement", "title": "statement",
            "number": "stat", "numbers": "stat", "data": "stat",
            "compare": "contrast", "comparison": "contrast", "versus": "contrast", "vs": "contrast",
            "steps": "list", "bullets": "list", "bullet": "list",
            "quote": "quote", "citation": "quote",
            "photo": "photo_full", "image": "photo_full", "picture": "photo_full", "full": "photo_full",
            "split_photo": "photo_split", "screenshot": "photo_plate", "screen": "photo_plate",
            "end": "closing", "outro": "closing", "intro": "cover", "opening": "cover",
            "hook": "cover", "summary": "closing",
        }
        layout = layout_aliases.get(raw_layout, raw_layout)
        if index == 1 and raw_layout in ("hook", "intro", "opening", "title"):
            layout = "cover"
        if index == len(raw) and raw_layout in ("summary", "end", "outro"):
            layout = "closing"
        visual_peek = entry.get("visual") if isinstance(entry.get("visual"), dict) else {}
        has_photo_peek = bool(visual_peek.get("file")) or str(visual_peek.get("kind") or "").lower() in ("photo", "image", "picture")
        if layout in ("cover", "closing") and has_photo_peek and index not in (1, len(raw)):
            layout = "photo_full"
        if raw_layout in ALLOWED and raw_layout not in ("hook", "summary"):
            # Preserve explicit modern layouts such as photo_split/contrast/list/quote.
            layout = raw_layout
        if layout not in ALLOWED:
            raise PreparedError(
                f"scene #{index} has an unsupported layout '{layout}'; "
                f"use cover, {', '.join(STYLES)}, or closing"
            )
        voiceover = str(entry.get("voiceover") or "").strip()
        raw_on_screen = str(entry.get("on_screen") or voiceover).strip()
        if len(voiceover) > 120:
            raise PreparedError(f"第 {index} 幕旁白 {len(voiceover)} 字超过 120 字上限，请删去 {len(voiceover) - 105} 字或拆成两幕（不要靠截断）")
        if len(raw_on_screen) > 40:
            raise PreparedError(f"第 {index} 幕标题 {len(raw_on_screen)} 字超过 40 字上限，请缩短为 4–14 字短语")
        raw_words = entry.get("keywords") or []
        if not isinstance(raw_words, list):
            raw_words = [str(raw_words)]
        entry = dict(entry, keywords=[str(w).strip()[:8] for w in raw_words if str(w).strip()][:4])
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
            # A photo layout without a photo falls back to type rather than aborting the build.
            layout = "statement"
        if visual.kind == "photo" and layout not in PHOTO_LAYOUTS and layout not in ("summary", "closing", "hook", "cover"):
            # The writer attached a real picture; show the picture instead of rejecting the board.
            layout = "photo_plate" if visual.clean is False and layout in ("quote", "contrast") else "photo_full"
        on_screen_raw = str(entry.get("on_screen") or voiceover).strip()[:40]
        if len(on_screen_raw) < 2:
            on_screen_raw = (on_screen_raw + voiceover.strip())[:2]
        if layout == "stat" and not any(ch.isdigit() for ch in on_screen_raw):
            # Keep this conservative and in sync with src/shared/script.js.
            import re as _re
            digits = _re.findall(r"[0-9]+(?:\.[0-9]+)?", voiceover)
            m = _re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(%|％|纳米|nm|倍|核|GB|TB|MB|毫秒|秒|分钟|小时|年|月|美元|元|万元|亿元)(?![A-Za-z0-9])", voiceover, _re.I)
            before = voiceover[:m.start()].rstrip() if m else ""
            label = f"{m.group(0)} {on_screen_raw}" if m else ""
            after = voiceover[m.end():].lstrip() if m else ""
            ambiguous = (_re.search(r"(?:第|负|约|近|超|不到|超过|至少|至多|不足|大概|差不多|将近|多于|少于|大于|小于|高于|低于|不满|最多|最少|上限|下限|[A-Za-z+\-−~≈<>±≤≥≲≳～])$", before)
                         or _re.search(r"^(?:左右|上下|以上|以下|以内|以外|开外|出头|有余|多|半|到|至|[~～±–—\-])", after))
            if len(digits) == 1 and m and not ambiguous and len(label) <= 40:
                on_screen_raw = label
            else:
                layout = "statement"
        # Keep keywords that actually appear in the narration (so kinetic highlight
        # timing matches speech); for contrast also accept two-syllable prefixes.
        spoken_words = []
        for word in entry.get("keywords") or []:
            w = str(word).strip()[:8]
            if not w or w in spoken_words:
                continue
            if w in voiceover or (layout == "contrast" and w[:2] in voiceover):
                spoken_words.append(w)
        keywords = spoken_words
        if layout == "contrast" and len(keywords) < 2:
            layout = "statement"
        if layout == "list" and len(keywords) < 2:
            layout = "statement"
        transition = str(entry.get("transition") or "").strip()
        if transition not in TRANSITIONS:
            transition = "dissolve" if visual.kind == "photo" else "cut"
        scenes.append(Scene(
            id=f"s{index:02d}",
            layout=layout,
            voiceover=voiceover[:120],
            on_screen=on_screen_raw,
            visual=visual,
            evidence_ids=evidence_ids,
            keywords=keywords,
            transition=transition,
        ))
    if free and not 3<=len(scenes)<=90:
        raise PreparedError('director: expected 3–90 scenes')
    if free and all(s.poster is None for s in scenes):
        from .render.director import visible
        if not any(visible(l,.5) for l in scenes[0].layers):
            raise PreparedError('choose a visible poster time; the default frame is blank')
    if free and sum(s.poster is not None for s in scenes)>1:
        raise PreparedError('only one poster frame is allowed')
    if not free and not MIN_SCENES <= len(scenes) <= MAX_SCENES:
        raise PreparedError(
            f"a 3-minute cut needs {MIN_SCENES}-{MAX_SCENES} scenes, got {len(scenes)}"
        )
    if not free and scenes[0].layout not in ("cover", "hook"):
        raise PreparedError("the first scene must use layout 'cover' (or the legacy 'hook')")
    if not free and scenes[-1].layout not in ("closing", "summary"):
        raise PreparedError("the last scene must use layout 'closing' (or the legacy 'summary')")
    # Terminology: a proper noun must keep its original spelling. "超微半导体" in a
    # script whose subject is AMD makes the narrator say one thing while the caption
    # shows another, which is the exact complaint this check exists to prevent.
    rows = [{"voiceover": scene.voiceover, "on_screen": scene.on_screen,
             "keywords": list(scene.keywords)+[l['text'] for l in scene.layers or [] if 'text' in l]} for scene in scenes]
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
        board = parse_scenes(_field(payload, "scenes"), evidence, directory.parent)
        board.title = str(payload.get("topic") or board.title)[:60]
        return evidence, board
    for name in ("job.json", "script.json"):
        candidate = directory / name
        if candidate.is_file():
            payload = json.loads(candidate.read_text(encoding="utf-8"))
            evidence = parse_evidence(_field(payload, "evidence"))
            board = parse_scenes(_field(payload, "scenes"), evidence, base_dir=directory)
            board.title = str(payload.get("topic") or board.title)[:60]
            return evidence, board
    evidence_path = directory / "evidence.json"
    storyboard_path = directory / "storyboard.json"
    if evidence_path.is_file() and storyboard_path.is_file():
        evidence = Evidence.model_validate_json(evidence_path.read_text(encoding="utf-8"))
        board = Storyboard.model_validate_json(storyboard_path.read_text(encoding="utf-8"))
        if any(s.layers is not None or s.layout=='canvas' for s in board.scenes):
            rebuilt=parse_scenes([s.model_dump(exclude_none=True) for s in board.scenes],evidence,directory)
            rebuilt.title=board.title
            return evidence,rebuilt
        known = {item.id for item in evidence.items}
        for number, scene in enumerate(board.scenes, start=1):
            visual = parse_visual(scene.visual.model_dump(), number, base_dir=directory)
            scene.visual = visual
            if scene.layout in PHOTO_LAYOUTS and visual.kind != "photo":
                scene.layout = "statement"
            elif visual.kind == "photo" and scene.layout not in PHOTO_LAYOUTS and scene.layout not in ("summary", "closing", "hook", "cover"):
                scene.layout = "photo_full"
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