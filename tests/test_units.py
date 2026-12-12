"""Contract tests that do not need network, ffmpeg or a TTS key."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from videokit.schemas import Brief, Evidence, EvidenceItem, Scene, Storyboard, Visual  # noqa: E402
from videokit import prepared, storyboard, timeline  # noqa: E402


def _evidence() -> Evidence:
    return Evidence(items=[
        EvidenceItem(id="ev_01", title="t1", url="https://example.org/a", site="example.org",
                     fetched_at="2026-01-01T00:00:00+00:00", quote="蓝光更容易被空气分子散射，强度与波长四次方有关。"),
        EvidenceItem(id="ev_02", title="t2", url="https://example.org/b", site="example.org",
                     fetched_at="2026-01-01T00:00:00+00:00", quote="日落时阳光穿过更厚的大气层，蓝光被散射掉。"),
    ])


def test_brief_rejects_blank_topic():
    with pytest.raises(Exception):
        Brief(topic="   ")


def test_scene_id_pattern():
    with pytest.raises(Exception):
        Scene(id="scene1", voiceover="abc", on_screen="x")


def test_unknown_evidence_is_dropped():
    payload = {"title": "t", "scenes": [
        {"layout": "hook", "voiceover": "开场一句话说明主题", "on_screen": "开场", "evidence_ids": ["ev_01"]},
        {"layout": "points", "voiceover": "这句引用了不存在的证据编号", "on_screen": "分点", "evidence_ids": ["ev_99"]},
        {"layout": "summary", "voiceover": "以上内容都能在原文里核对", "on_screen": "总结", "evidence_ids": []},
    ]}
    board = storyboard.from_llm(payload, _evidence())
    assert board.scenes[1].evidence_ids == []


def test_deterministic_fallback_binds_every_scene():
    board = storyboard.from_evidence("为什么天空是蓝色的", _evidence())
    for scene in board.scenes:
        if scene.layout != "summary":
            assert scene.evidence_ids


def test_caption_split_keeps_all_text():
    text = "空气分子对波长较短的蓝光散射更强，散射强度大致与波长的四次方成反比。"
    chunks = timeline.split_caption(text)
    assert "".join(chunks) == text
    assert all(len(chunk) <= 19 for chunk in chunks)


def test_caption_windows_cover_scene():
    captions = timeline.distribute(["第一句字幕。", "第二句字幕更长一些。"], 10.0, 4.0)
    assert captions[0].start == 10.0
    assert captions[-1].end == pytest.approx(14.0, abs=0.01)
    assert all(c.end > c.start for c in captions)


def test_srt_format_is_ordered():
    captions = timeline.distribute(["一。", "二。"], 0.0, 2.0)
    text = timeline.srt(captions)
    assert text.startswith("1\n00:00:00,000 --> ")
    assert "\n2\n" in text


def test_storyboard_requires_three_scenes():
    with pytest.raises(Exception):
        Storyboard(title="x", scenes=[Scene(id="s01", voiceover="一句话", on_screen="画面", visual=Visual())])


def test_geometry_both_aspects():
    from videokit.schemas import geometry
    assert geometry("9x16", False) == (1080, 1920)
    assert geometry("9x16", True) == (540, 960)
    assert geometry("16x9", False) == (1920, 1080)
    assert geometry("16x9", True) == (960, 540)


def test_timeline_variant_keeps_timing_and_captions():
    from videokit.schemas import Caption, Timeline, TimelineScene
    scene = TimelineScene(id="s01", layout="hook", start=0.0, end=3.0, audio="audio/s01.mp3",
                          background="", captions=[Caption(start=0.0, end=3.0, text="一句字幕。")])
    base = Timeline(duration=3.0, voice="v", scenes=[scene], aspects=["9x16", "16x9"])
    portrait = base.variant("9x16", False)
    landscape = base.variant("16x9", False)
    assert (portrait.width, portrait.height) == (1080, 1920)
    assert (landscape.width, landscape.height) == (1920, 1080)
    assert landscape.scenes[0].captions == portrait.scenes[0].captions
    assert landscape.duration == portrait.duration


def test_landscape_layout_keeps_readable_measure():
    from videokit.render.draw import Layout
    portrait = Layout(1080, 1920)
    landscape = Layout(1920, 1080)
    # Type scales with the short edge, so both aspects share one font size...
    assert portrait.unit == landscape.unit
    # ...and 16:9 leaves margins instead of stretching text across the frame.
    assert portrait.content_width / portrait.width > landscape.content_width / landscape.width
    assert landscape.content_width / landscape.width < 0.8


def test_deterministic_budget_respects_target():
    board = storyboard.from_evidence("为什么天空是蓝色的", _evidence(), 45)
    total = sum(storyboard.estimate_seconds(scene.voiceover) for scene in board.scenes)
    assert total <= 45
    assert board.scenes[0].layout == "hook"
    assert board.scenes[-1].layout == "summary"


def test_prepared_rejects_unknown_evidence_with_scene_number():
    evidence = prepared.parse_evidence([
        {"url": "https://a/b", "quote": "足够长的摘录内容用于测试断言绑定"},
    ])
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes([
            {"layout": "hook", "voiceover": "开场先说一句问题", "evidence_ids": ["ev_01"]},
            {"layout": "points", "voiceover": "中段引用了不存在的编号", "evidence_ids": ["ev_09"]},
            {"layout": "summary", "voiceover": "结尾收一下", "evidence_ids": []},
        ], evidence)
    assert "scene #2" in str(error.value) and "ev_09" in str(error.value)


def test_prepared_requires_evidence_for_non_summary_scenes():
    evidence = prepared.parse_evidence([{"url": "https://a/b", "quote": "足够长的摘录内容用于测试断言绑定"}])
    with pytest.raises(prepared.PreparedError):
        prepared.parse_scenes([
            {"layout": "hook", "voiceover": "开场先说一句问题", "evidence_ids": ["ev_01"]},
            {"layout": "points", "voiceover": "这一句没有引用证据", "evidence_ids": []},
            {"layout": "summary", "voiceover": "结尾收一下", "evidence_ids": []},
        ], evidence)


def test_prepared_requires_hook_and_summary():
    evidence = prepared.parse_evidence([{"url": "https://a/b", "quote": "足够长的摘录内容用于测试断言绑定"}])
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes([
            {"layout": "points", "voiceover": "第一幕不是开场", "evidence_ids": ["ev_01"]},
            {"layout": "points", "voiceover": "中间一句", "evidence_ids": ["ev_01"]},
            {"layout": "summary", "voiceover": "结尾收一下", "evidence_ids": []},
        ], evidence)
    assert "hook" in str(error.value)


def test_prepared_scene_ids_are_renumbered():
    evidence = prepared.parse_evidence([{"url": "https://a/b", "quote": "足够长的摘录内容用于测试断言绑定"}])
    board = prepared.parse_scenes([
        {"layout": "hook", "voiceover": "开场先说一句问题", "evidence_ids": ["ev_01"]},
        {"layout": "points", "voiceover": "中间这一句", "evidence_ids": ["ev_01"]},
        {"layout": "summary", "voiceover": "结尾收一下", "evidence_ids": []},
    ], evidence)
    assert [scene.id for scene in board.scenes] == ["s01", "s02", "s03"]
    assert board.sources_line.startswith("信息来源：")


def test_prepared_loads_combined_and_split_files(tmp_path):
    job = {
        "topic": "演示",
        "evidence": [{"url": "https://a/b", "quote": "足够长的摘录内容用于测试断言绑定"}],
        "scenes": [
            {"layout": "hook", "voiceover": "开场先说一句问题", "evidence_ids": ["ev_01"]},
            {"layout": "points", "voiceover": "中间这一句", "evidence_ids": ["ev_01"]},
            {"layout": "summary", "voiceover": "结尾收一下", "evidence_ids": []},
        ],
    }
    import json
    (tmp_path / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    evidence, board = prepared.load(tmp_path)
    assert len(evidence.items) == 1 and len(board.scenes) == 3
    split = tmp_path / "split"
    split.mkdir()
    (split / "evidence.json").write_text(evidence.model_dump_json(), encoding="utf-8")
    (split / "storyboard.json").write_text(board.model_dump_json(), encoding="utf-8")
    evidence2, board2 = prepared.load(split)
    assert len(evidence2.items) == 1 and len(board2.scenes) == 3
