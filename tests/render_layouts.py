"""Renders every composition in both aspects, with a caption, for visual review.

This is the check that catches the problems unit tests cannot: a headline that
collides with the caption band, a panel that runs off the frame, type that is
technically inside the box but visually cramped. It writes one PNG per
composition per aspect and reports the geometric invariants it can verify without
looking at the pixels.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from videokit.render import draw, grid as grid_mod, layouts  # noqa: E402

SCENE = SimpleNamespace(
    on_screen="算力便宜了两个数量级",
    keywords=["制程进步", "架构优化", "规模效应"],
    voiceover="算力便宜了两个数量级，这背后是制程、架构和规模三件事同时发生。",
)

CASES = [
    ("statement", "算力便宜了两个数量级"),
    ("contrast", "国产替代还是全球分工"),
    ("list", "成本下降的三个来源"),
    ("quote", "把算力做成水电"),
    ("cover", "AI 芯片的算力经济学"),
    ("closing", "结论：便宜来自三处叠加"),
]


def run(out_dir: Path) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    problems = 0
    for width, height in ((1080, 1920), (1920, 1080)):
        g = grid_mod.Grid.of(width, height)
        aspect = f"{width}x{height}"
        for name, headline in CASES:
            scene = SimpleNamespace(on_screen=headline, keywords=SCENE.keywords,
                                    voiceover=SCENE.voiceover)
            painter = layouts.LAYOUTS[name]
            canvas = painter(g, scene, index=1, total=6, dark=False,
                             sources="信息来源：arxiv.org、github.com、ieee.org")
            # Compose the caption strip exactly as the encoder does.
            layout = draw.Layout(width, height)
            band = draw.caption_band("算力便宜了两个数量级，这背后是制程、", layout,
                                     draw.Palette())
            canvas.paste(band.convert("RGB"), (0, height - band.height),
                         band.split()[-1] if band.mode == "RGBA" else None)
            target = out_dir / f"{aspect}_{name}.png"
            canvas.save(target, "PNG")
            # Invariants: the caption band must not touch the body, and the body
            # must leave room for at least one line of type.
            body = g.body_bottom - g.body_top
            if body < g.scale.display:
                print(f"  !! {aspect} {name}: body only {body}px")
                problems += 1
            if g.caption_top <= g.body_bottom:
                print(f"  !! {aspect} {name}: caption overlaps body")
                problems += 1
            print(f"  {aspect} {name}: body={body}px -> {target.name}")
    print(f"{'FAILED' if problems else 'PASSED'}: {problems} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out" / "layouts"
    sys.exit(run(target))