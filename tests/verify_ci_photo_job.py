"""Runs the exact CI entrypoint for a prepared job, with the TTS call stubbed.

`videokit make --job entries/<id>` is what the workflow runs. Everything else in it —
validating the authored board, copying the job's photos into the output folder,
composing frames, encoding, verifying and writing sources — is the same code that
runs on a runner. Only the network synthesiser is replaced, so this check is about
the seams a photo scene crosses inside CI, not about speech.

Run it explicitly (it encodes a full 3-minute preview, so it is not part of the
default suite):

    python tests/verify_ci_photo_job.py
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from videokit import pipeline, verify  # noqa: E402
from videokit.config import Settings  # noqa: E402
from videokit.providers import tts as tts_provider  # noqa: E402
from videokit.schemas import Brief  # noqa: E402
from videokit import timeline as timeline_stage  # noqa: E402


FILL = ("这一句用来把旁白写满，让密度检查通过，同时保证字幕切片规则被真实执行；"
        "再加上一段补充说明，让每幕的文字密度达到三分钟成片的要求。")


def _make_job(root: Path) -> Path:
    job = root / "job"
    (job / "photo").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path("/sdcard/DCIM/Camera/IMG_20260107_031722963.jpg"), job / "photo" / "s03.jpg")
    shutil.copyfile(Path("/sdcard/DCIM/Camera/IMG_20251130_095226879.jpg"), job / "photo" / "s11.jpg")
    evidence = [{"id": "ev_01", "url": "https://example.org/a", "site": "example.org",
                 "title": "示例", "quote": "这是一段足够长的原文摘录，用来支撑断言并且可以逐字核对。"}]
    scenes = []
    for index in range(1, 19):
        if index == 1:
            layout = "cover"
        elif index == 18:
            layout = "closing"
        elif index in (3, 11):
            layout = "photo_full" if index == 3 else "photo_split"
        elif index == 5:
            layout = "stat"
        else:
            layout = "statement" if index % 2 else "contrast"
        scene = {
            "layout": layout,
            "voiceover": f"第{index}幕讲一件事，{FILL}",
            "on_screen": "成本下降 35%" if layout == "stat" else f"第{index}幕的要点",
            "keywords": ["要点", f"第{index}"],
            "evidence_ids": [] if index == 18 else ["ev_01"],
        }
        if layout.startswith("photo"):
            scene["visual"] = {
                "kind": "photo", "file": f"photo/s{index:02d}.jpg", "focus": [0.52, 0.42],
                "motion": "pan_left" if index == 11 else "zoom_in", "label": "实拍示例",
                "source": "example.org", "credit": "Author", "url": "https://example.org/a",
            }
        scenes.append(scene)
    (job / "job.json").write_text(json.dumps(
        {"topic": "照片幕端到端（CI 入口）", "evidence": evidence, "scenes": scenes},
        ensure_ascii=False), encoding="utf-8")
    return job


def main() -> int:
    root = Path("/tmp/vk_ci_photo")
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    job = _make_job(root)

    # Stub the network synthesiser: a real encode needs audio, not a voice.
    def synth(text, voice, cache, rate, **kwargs):
        cache = Path(cache)
        cache.mkdir(parents=True, exist_ok=True)
        name = f"{abs(hash(text)) % 10**8}.mp3"
        target = cache / name
        if not target.exists():
            subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                            "-i", "anullsrc=r=44100:cl=mono", "-t", "10.0", str(target)], check=True)
        from videokit.pronounce import pronounce
        return str(target), 10.0, True, pronounce(text)

    tts_provider.synthesize = synth  # type: ignore[assignment]
    pipeline.tts_provider.synthesize = synth  # type: ignore[attr-defined]

    brief = Brief(topic="照片幕端到端（CI 入口）", duration=180, preview=True,
                  aspects=["16x9"], prepared=str(job))
    settings = Settings(offline=True)
    result = pipeline.make(brief, root / "outputs", settings)
    print("status:", result.status, "scenes:", result.scenes, "duration:", result.duration)
    print("missing:", result.missing)
    print("error:", result.error)
    work = root / "outputs" / result.job_id
    print("photo copied into work dir:", (work / "photo" / "s03.jpg").is_file())
    if result.status == "ok" and result.video:
        base = timeline_stage.load(work)
        print("photo scenes in timeline:", sum(1 for scene in base.scenes if scene.photo))
        print("photo frame check:", verify.photo_problems(Path(result.video), base, work))
        sources = (work / "sources.md").read_text(encoding="utf-8")
        print("sources lists photos:", "原图：" in sources)
        covers = sorted((work / "covers").glob("*.png"))
        print("covers:", [cover.name for cover in covers])
        print("has photographic cover:", any("photo" in cover.name for cover in covers))
    return 0 if result.status == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())