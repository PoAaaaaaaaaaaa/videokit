"""Checks and prepares photographs for the video pipeline.

The editor runtime can download bytes but cannot decode or measure an image, and it
cannot tell a broken JPEG from a working one. This helper is the small, dependency-
light bridge: it measures a candidate, produces a preview the assistant can look at,
and audits a whole job folder before a paid build starts.

Every command prints one JSON line on stdout, so the caller reads a value rather than
parsing prose. `probe` never raises for a bad picture — a file that cannot be decoded
is precisely the answer the caller needs.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

MIN_SIDE = 500
MAX_BYTES = 16 * 1024 * 1024
PREVIEW_SIDE = 1280


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _open(path: Path):
    from PIL import Image, ImageOps

    with Image.open(path) as raw:
        if raw.width * raw.height > 36_000_000:
            raise ValueError("image exceeds 36 megapixels")
        raw.load()
        upright = ImageOps.exif_transpose(raw)
        return upright.convert("RGB")


def probe(path: Path, preview: Path | None = None) -> dict:
    """Measures one image: size, format, aspect and how flat or sharp it is."""
    from PIL import ImageStat

    if not path.is_file():
        return {"ok": False, "error": "file not found", "path": str(path)}
    size = path.stat().st_size
    if size <= 1024:
        return {"ok": False, "error": "file is empty", "path": str(path), "bytes": size}
    if size > MAX_BYTES:
        return {"ok": False, "error": "file is larger than 16 MiB", "path": str(path), "bytes": size}
    try:
        image = _open(path)
    except Exception as error:  # noqa: BLE001 - a decode failure is the result
        return {"ok": False, "error": f"cannot decode: {error}", "path": str(path), "bytes": size}
    width, height = image.size
    grey = image.convert("L")
    stat = ImageStat.Stat(grey)
    report = {
        "ok": width >= MIN_SIDE and height >= MIN_SIDE,
        "path": str(path),
        "bytes": size,
        "width": width,
        "height": height,
        "aspect": round(width / max(1, height), 4),
        "mean": round(stat.mean[0], 2),
        "stddev": round(stat.stddev[0], 2),
        "sha1": hashlib.sha1(path.read_bytes()).hexdigest()[:16],
    }
    if not report["ok"]:
        report["error"] = f"too small: {width}x{height}; need at least {MIN_SIDE}px on the short side"
    elif report["stddev"] < 4.0:
        # A near-uniform file is usually a placeholder, a tracker pixel or a failed crop.
        report["ok"] = False
        report["error"] = "image is almost flat; probably a placeholder, not a photograph"
    if preview is not None:
        report.update(preview=str(preview), preview_ok=False)
        if report["ok"]:
            try:
                _save_preview(image, preview)
                report["preview_ok"] = True
            except Exception as exc:
                report.update(ok=False, error=f"thumbnail failed: {exc}")
    return report


def _save_preview(image, target: Path) -> None:
    image.thumbnail((PREVIEW_SIDE, PREVIEW_SIDE))
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "JPEG", quality=86, optimize=True)


def thumbnail(source: Path, target: Path) -> dict:
    """Writes a viewing copy: upright, JPEG, capped at PREVIEW_SIDE on the long edge."""
    try:
        image = _open(source)
    except Exception as error:  # noqa: BLE001
        return {"ok": False, "error": f"cannot decode: {error}"}
    _save_preview(image, target)
    return {"ok": True, "path": str(target), "width": image.size[0], "height": image.size[1]}


def check_dir(directory: Path) -> dict:
    """Audits every picture a prepared job references, before the build pays for it."""
    problems: list[str] = []
    seen: list[dict] = []
    for pattern in ("**/*.jpg", "**/*.jpeg", "**/*.png", "**/*.webp"):
        for path in sorted(directory.glob(pattern)):
            result = probe(path)
            seen.append({"path": str(path.relative_to(directory)), "ok": result["ok"],
                         "width": result.get("width"), "height": result.get("height"),
                         "error": result.get("error", "")})
            if not result["ok"]:
                problems.append(f"{path.relative_to(directory)}: {result.get('error')}")
    return {"ok": not problems, "count": len(seen), "images": seen, "problems": problems}


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        _emit({"ok": False, "error": "usage: probe <file> | thumb <src> <dst> | check <dir>"})
        return 2
    command = argv[1]
    if command == "batch" and 3 <= len(argv) <= 42:
        _emit({"images": [probe(Path(f)) for f in argv[2:]]})
        return 0
    if command == "prep" and len(argv) == 4:
        _emit(probe(Path(argv[2]), Path(argv[3])))
        return 0
    if command == "prep_batch" and 4 <= len(argv) <= 62 and len(argv) % 2 == 0:
        _emit({"results": [probe(Path(argv[i]), Path(argv[i + 1])) for i in range(2, len(argv), 2)]})
        return 0
    if command == "probe" and len(argv) >= 3:
        _emit(probe(Path(argv[2])))
        return 0
    if command == "thumb" and len(argv) >= 4:
        _emit(thumbnail(Path(argv[2]), Path(argv[3])))
        return 0
    if command == "check" and len(argv) >= 3:
        _emit(check_dir(Path(argv[2])))
        return 0
    _emit({"ok": False, "error": f"unknown command: {command}"})
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))