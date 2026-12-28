"""Prints a one-screen summary of an authored job for CI logs."""

from __future__ import annotations

import sys
from pathlib import Path

from . import prepared
from .storyboard import estimate_seconds


def main(argv: list[str]) -> int:
    target = Path(argv[1] if len(argv) > 1 else "entries/latest").resolve()
    try:
        evidence, board = prepared.load(target)
    except prepared.PreparedError as error:
        print(f"prepared job rejected: {error}", file=sys.stderr)
        return 2
    chars = sum(len(scene.voiceover) for scene in board.scenes)
    spoken = sum(estimate_seconds(scene.voiceover) for scene in board.scenes)
    print(f"title: {board.title}")
    print(f"evidence: {len(evidence.items)}  scenes: {len(board.scenes)}")
    print(f"narration: {chars} chars, about {spoken:.1f}s")
    photos = 0
    for scene in board.scenes:
        visual = scene.visual
        photo = ""
        if scene.layers:
            files=[l['file'] for l in scene.layers if 'file' in l]
            photos+=len(files)
            photo=f' [{len(scene.layers)} layers; {len(files)} images]'
        if visual.kind == "photo" and visual.file:
            photos += 1
            photo = f" [photo {visual.file}]"
        print(f"  {scene.id} [{scene.layout}] {scene.on_screen} -> {', '.join(scene.evidence_ids) or 'none'}{photo}")
    print(f"photos: {photos}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))