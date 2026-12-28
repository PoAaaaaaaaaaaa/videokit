"""Writes sources.md: every main claim next to the original URL it came from."""
from __future__ import annotations

from pathlib import Path

from .schemas import Evidence, Storyboard


def _photo_rows(board: Storyboard) -> list[str]:
    """One entry per distinct photo, so every image in the cut has a named origin."""
    rows: list[str] = []
    seen: set[str] = set()
    for scene in board.scenes:
        if scene.layers:
            from .schemas import Visual
            visuals=[Visual(kind='photo',**l) for l in scene.layers if 'file' in l]
        else:
            visuals=[scene.visual]
        for visual in visuals:
            if visual.kind != "photo" or not visual.file or visual.file in seen:
                continue
            seen.add(visual.file)
            credit = " · ".join(part for part in (visual.source, visual.credit) if part) or "来源未注明"
            rows.append(f"- **{visual.label or scene.on_screen}** — `{visual.file}` · {credit}")
            rows.append(f"  - 原图：{visual.url or '（本地图片）'}")
            if visual.license:
                rows.append(f"  - 使用依据：{visual.license}")
            if visual.query:
                rows.append(f"  - 检索词：{visual.query}")
    return rows

def build(board: Storyboard, evidence: Evidence, template: str) -> str:
    by_id = {item.id: item for item in evidence.items}
    lines = [f"# {board.title}", "", "画面：AI 自由分镜" if board.scenes[0].layers else f"模板：{template}", ""]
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
    photos = _photo_rows(board)
    if photos:
        lines.extend(photos)
        lines.append("")
        lines.append("素材包括实拍或资料图，版权归原作者；引用不改变其授权状态，"
                     "发布前请按各来源的许可条款确认可商用范围。")
    else:
        lines.append("- 画面：文字与图形合成，未使用第三方图片。")
    lines.append("- 字体：Noto Serif CJK SC 与 Noto Sans CJK SC（SIL Open Font License 1.1）。")
    lines.append("- 配音：由所选 TTS 服务合成，未包含第三方配乐。")
    lines.append("")
    return "\n".join(lines)


def write(board: Storyboard, evidence: Evidence, template: str, work_dir: Path) -> Path:
    target = work_dir / "sources.md"
    target.write_text(build(board, evidence, template), encoding="utf-8")
    return target
