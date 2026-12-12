"""Writes sources.md: every main claim next to the original URL it came from."""
from __future__ import annotations

from pathlib import Path

from .schemas import Evidence, Storyboard


def build(board: Storyboard, evidence: Evidence, template: str) -> str:
    by_id = {item.id: item for item in evidence.items}
    lines = [f"# {board.title}", "", f"模板：{template}", ""]
    lines.append("## 主要事实与原文")
    lines.append("")
    for scene in board.scenes:
        if not scene.evidence_ids:
            continue
        lines.append(f"- **{scene.on_screen}** — {scene.voiceover}")
        for evidence_id in scene.evidence_ids:
            item = by_id.get(evidence_id)
            if item is None:
                continue
            lines.append(f"  - {item.id} · {item.title} · {item.site}")
            lines.append(f"    - 原文：{item.url}")
            lines.append(f"    - 摘录：“{item.quote}”")
    lines.append("")
    lines.append("## 画面与素材署名")
    lines.append("")
    lines.append("- 画面：内置图解与模板排版生成，未使用第三方图片。")
    lines.append("- 字体：Noto Sans CJK（SIL Open Font License 1.1）。")
    lines.append("- 配音：由所选 TTS 服务合成，未包含第三方配乐。")
    lines.append("")
    return "\n".join(lines)


def write(board: Storyboard, evidence: Evidence, template: str, work_dir: Path) -> Path:
    target = work_dir / "sources.md"
    target.write_text(build(board, evidence, template), encoding="utf-8")
    return target
