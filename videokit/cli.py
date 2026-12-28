"""`videokit make|render|doctor`: JSON on stdout, progress on stderr."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import pipeline
from .config import Settings
from .schemas import Brief


def _emit(payload: dict) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def _log(message: str) -> None:
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


def _doctor(args) -> int:
    from .render.fonts import find_font

    settings = Settings.from_env()
    report: dict[str, object] = {"status": "ok", "settings": settings.redacted()}
    try:
        report["font"] = find_font()
    except Exception as exc:
        report["status"] = "failed"
        report["font_error"] = str(exc)
    for binary in ("ffmpeg", "ffprobe"):
        from shutil import which
        present = which(binary) is not None
        report[binary] = present
        if not present:
            report["status"] = "failed"
    _emit(report)
    return 0 if report["status"] == "ok" else 1


def _prepared_topic(path: str | None) -> str:
    """Derives a display topic from an authored job so callers can omit it.

    Reads the raw JSON only: running full validation here would raise an unrelated
    "a topic is required" before the pipeline can report the real defect (a board
    that is too thin, a bad layout, an unbound evidence id).
    """
    if not path:
        return ""
    import json
    try:
        candidate = Path(path)
        if candidate.is_dir():
            candidate = next((candidate / name for name in ("job.json", "script.json", "storyboard.json") if (candidate / name).is_file()), candidate / "job.json")
        payload = json.loads(candidate.read_text(encoding="utf-8"))
    except Exception:
        return ""
    topic = str(payload.get("topic") or "").strip()
    if topic:
        return topic
    evidence = payload.get("evidence") or []
    if isinstance(evidence, list) and evidence and isinstance(evidence[0], dict):
        return str(evidence[0].get("title") or "").strip()[:60]
    return ""

def _make(args) -> int:
    settings = Settings.from_env()
    aspects = [value.strip() for value in args.aspects.split(",") if value.strip()]
    if not aspects or any(value not in {"9x16", "16x9"} for value in aspects):
        _emit({"status": "failed", "error": "--aspects accepts 9x16, 16x9, or both"})
        return 2
    prepared = None
    if args.job:
        candidate = Path(args.job).resolve()
        if not candidate.exists():
            _emit({"status": "failed", "error": f"prepared job not found: {candidate}"})
            return 2
        prepared = str(candidate)
    topic = (args.topic or "").strip()
    if not topic:
        topic = _prepared_topic(prepared) if prepared else ""
    if len(topic) < 2:
        _emit({"status": "failed", "error": "a topic is required (or a prepared job with a title)"})
        return 2
    brief = Brief(topic=topic, template=args.template, duration=args.duration,
                  preview=args.preview, fixture=args.fixture, aspects=aspects, prepared=prepared)
    _log(f"videokit: topic={brief.topic!r} template={brief.template} duration={brief.duration}s preview={brief.preview}")
    _log("videokit: collecting evidence…")
    result = pipeline.make(brief, Path(args.out).resolve(), settings)
    payload = json.loads(result.model_dump_json())
    payload["downloads"] = {name: str(Path(path).resolve()) for name, path in result.videos.items()}
    _emit(payload)
    if result.status != "ok":
        _log(f"videokit: {result.status}: {result.error or ''}")
        return 2
    _log(f"videokit: wrote {result.video}")
    return 0


def _render(args) -> int:
    work_dir = Path(args.job).resolve()
    if not (work_dir / "timeline.json").exists():
        _emit({"status": "failed", "error": f"no timeline.json in {work_dir}"})
        return 2
    result = pipeline.render_existing(work_dir, preview=args.preview)
    _emit(json.loads(result.model_dump_json()))
    return 0 if result.status == "ok" else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="videokit", description="Evidence-first video compositor")
    sub = parser.add_subparsers(dest="command", required=True)
    make_parser = sub.add_parser("make", help="collect evidence and render one video")
    make_parser.add_argument("topic", nargs="?", default="")
    make_parser.add_argument("--template", default="director", choices=["director","explain-v1"])
    make_parser.add_argument("--duration", type=int, default=180, help="target seconds, minimum 180")
    make_parser.add_argument("--preview", action="store_true", help="half-size low-bitrate preview")
    make_parser.add_argument("--aspects", default="16x9", help="comma list: 16x9 (only 16:9 is produced)")
    make_parser.add_argument("--out", default="./outputs")
    make_parser.add_argument("--fixture", default=None, help="reuse a saved evidence.json instead of searching")
    make_parser.add_argument("--job", default=None,
                            help="render an authored job (evidence + scenes) without searching")
    make_parser.set_defaults(func=_make)
    render_parser = sub.add_parser("render", help="re-render a saved job offline")
    render_parser.add_argument("job")
    render_parser.add_argument("--preview", action="store_true")
    render_parser.set_defaults(func=_render)
    doctor_parser = sub.add_parser("doctor", help="check ffmpeg, fonts and configured providers")
    doctor_parser.set_defaults(func=_doctor)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
