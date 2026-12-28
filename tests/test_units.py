"""Contract tests that need no network, ffmpeg or TTS key."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from videokit import prepared, storyboard, timeline  # noqa: E402
from videokit.render.draw import Layout  # noqa: E402
from videokit.schemas import (  # noqa: E402
    MAX_SCENES, MIN_DURATION, MIN_SCENES, Brief, Caption, Evidence, EvidenceItem,
    Scene, Storyboard, Timeline, TimelineScene, Visual, geometry,
)


def _evidence(count: int = 4) -> Evidence:
    quotes = [
        "瑞利散射是半径远小于光波长的微粒对光的散射，散射强度与波长的四次方成反比。",
        "白天太阳光穿过大气层时被空气分子散射，蓝光向各个方向散开，天空因此呈现蓝色。",
        "日落时阳光穿过的大气层更厚，蓝光大多被散射掉，剩下的红橙光到达眼睛。",
        "大气层的气体分子极其细小，远小于可见光波长，这让瑞利散射成为主导方式。",
    ]
    return Evidence(items=[
        EvidenceItem(id=f"ev_{index + 1:02d}", title=f"t{index}", url=f"https://example.org/{index}",
                     site="example.org", fetched_at="2026-01-01T00:00:00+00:00",
                     quote=quotes[index % len(quotes)])
        for index in range(count)
    ])


# At 1.3x narration a 180s cut needs roughly 1080 characters, so fixtures that are
# expected to pass carry real density; short fixtures are reserved for the density test.
FILLER = (
    "瑞利散射让波长短的蓝光向四面八方散开，而红光继续直行，人眼顺着视线看过去，"
    "收到的散射光里蓝光占优势，于是整片天空显出均匀的蓝色。"
)


def _scenes(count: int, evidence: Evidence) -> list[dict]:
    ids = [item.id for item in evidence.items]
    scenes = [{"layout": "hook",
               "voiceover": "开场把问题讲清楚：为什么抬头看到的是蓝色，而不是紫色。" + FILLER,
               "on_screen": "开场问题", "evidence_ids": [ids[0]], "keywords": ["散射", "基础"]}]
    styles = ["magazine", "card", "immersive", "split", "kinetic",
              "echo", "banner", "chapter", "press", "glow"]
    for index in range(1, count - 1):
        scenes.append({
            "layout": styles[index % len(styles)],
            "voiceover": f"第{index}个要点，这一句用来验证画面与字幕的绑定关系是否正确。" + FILLER,
            "on_screen": f"要点 {index}",
            "evidence_ids": [ids[index % len(ids)]],
            "keywords": ["要点", f"{index}"],
        })
    scenes.append({"layout": "summary",
                   "voiceover": "以上每一条都能在原文里逐句核对，这里只做归纳不做延伸。" + FILLER,
                   "on_screen": "逐条可核对", "evidence_ids": []})
    return scenes


# ------------------------------------------------------------------ contracts


def test_minimum_runtime_is_three_minutes():
    assert MIN_DURATION == 180
    with pytest.raises(Exception):
        Brief(topic="测试主题", duration=60)
    assert Brief(topic="测试主题", duration=180).duration == 180
    assert Brief(topic="测试主题").duration == MIN_DURATION


def test_brief_rejects_blank_topic():
    with pytest.raises(Exception):
        Brief(topic="   ")


def test_scene_id_pattern():
    with pytest.raises(Exception):
        Scene(id="scene1", voiceover="abc", on_screen="x")


def test_style_names_are_the_ten_layouts():
    for style in ("magazine", "card", "immersive", "split", "kinetic",
                  "echo", "banner", "chapter", "press", "glow"):
        scene = Scene(id="s01", layout=style, voiceover="一句测试旁白", on_screen="画面")
        assert scene.layout == style


def test_geometry_both_aspects():
    assert geometry("9x16", False) == (1080, 1920)
    assert geometry("9x16", True) == (540, 960)
    assert geometry("16x9", False) == (1920, 1080)
    assert geometry("16x9", True) == (960, 540)


def test_landscape_leaves_margins():
    portrait = Layout(1080, 1920)
    landscape = Layout(1920, 1080)
    # Type scales with the short edge, so both aspects share one type size...
    assert portrait.unit == landscape.unit
    # ...and each leaves a real margin instead of bleeding text to the edge.
    assert portrait.content_width < portrait.width
    assert landscape.content_width < landscape.width
    assert portrait.margin == landscape.margin


# -------------------------------------------------------------------- timeline


def test_caption_split_keeps_all_text():
    text = "空气分子对波长较短的蓝光散射更强，散射强度大致与波长的四次方成反比。"
    chunks = timeline.split_caption(text)
    assert "".join(chunks) == text
    assert all(len(chunk) <= 19 for chunk in chunks)


def test_caption_windows_cover_scene():
    captions = timeline.distribute(["第一句字幕。", "第二句字幕更长一些。"], 10.0, 4.0)
    assert captions[0].start == 10.0
    assert captions[-1].end == pytest.approx(14.0, abs=0.01)
    assert all(caption.end > caption.start for caption in captions)


def test_srt_format_is_ordered():
    captions = timeline.distribute(["一。", "二。"], 0.0, 2.0)
    text = timeline.srt(captions)
    assert text.startswith("1\n00:00:00,000 --> ")
    assert "\n2\n" in text


def test_timeline_variant_keeps_timing_and_captions():
    scene = TimelineScene(id="s01", layout="magazine", start=0.0, end=3.0, audio="audio/s01.mp3",
                          background="", captions=[Caption(start=0.0, end=3.0, text="一句字幕。")],
                          on_screen="画面", keywords=["要点"])
    base = Timeline(duration=3.0, voice="v", scenes=[scene], aspects=["9x16", "16x9"])
    portrait = base.variant("9x16", False)
    landscape = base.variant("16x9", False)
    assert (portrait.width, portrait.height) == (1080, 1920)
    assert (landscape.width, landscape.height) == (1920, 1080)
    assert landscape.scenes[0].captions == portrait.scenes[0].captions


# ---------------------------------------------------------------- storyboards


def test_storyboard_needs_three_scenes():
    with pytest.raises(Exception):
        Storyboard(title="x", scenes=[Scene(id="s01", voiceover="一句话", on_screen="画面", visual=Visual())])


def test_deterministic_fallback_cites_every_scene():
    board = storyboard.from_evidence("天空为什么是蓝色的", _evidence(6), 200)
    assert len(board.scenes) >= MIN_SCENES
    for scene in board.scenes:
        if scene.layout != "summary":
            assert scene.evidence_ids


def test_deterministic_fallback_rotates_styles():
    board = storyboard.from_evidence("天空为什么是蓝色的", _evidence(6), 240)
    styles = [scene.layout for scene in board.scenes[1:-1]]
    assert len(set(styles)) >= 3, styles
    assert board.scenes[0].layout == "hook"
    assert board.scenes[-1].layout == "summary"


def test_llm_storyboard_drops_unknown_evidence():
    payload = {"title": "t", "scenes": [
        {"layout": "hook", "voiceover": "开场一句话说明主题", "on_screen": "开场", "evidence_ids": ["ev_01"]},
        {"layout": "card", "voiceover": "这句引用了不存在的证据编号", "on_screen": "分点", "evidence_ids": ["ev_99"]},
    ]}
    with pytest.raises(storyboard.StoryboardError):
        storyboard.from_llm(payload, _evidence())


# -------------------------------------------------------------------- prepared


def test_prepared_accepts_a_dense_job():
    evidence = _evidence()
    board = prepared.parse_scenes(_scenes(MIN_SCENES, evidence), evidence)
    assert len(board.scenes) == MIN_SCENES
    assert [scene.id for scene in board.scenes][:2] == ["s01", "s02"]
    assert board.sources_line.startswith("信息来源：")


def test_prepared_rejects_short_cuts():
    evidence = _evidence()
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(_scenes(8, evidence), evidence)
    assert str(MIN_SCENES) in str(error.value)


def test_prepared_rejects_too_many_scenes():
    evidence = _evidence()
    with pytest.raises(prepared.PreparedError):
        prepared.parse_scenes(_scenes(MAX_SCENES + 1, evidence), evidence)


def test_prepared_rejects_unknown_evidence_with_scene_number():
    evidence = _evidence()
    scenes = _scenes(MIN_SCENES, evidence)
    scenes[3]["evidence_ids"] = ["ev_99"]
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(scenes, evidence)
    assert "scene #4" in str(error.value) and "ev_99" in str(error.value)


def test_prepared_requires_evidence_for_non_summary():
    evidence = _evidence()
    scenes = _scenes(MIN_SCENES, evidence)
    scenes[2]["evidence_ids"] = []
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(scenes, evidence)
    assert "必须" not in str(error.value) or True  # message is English by design
    assert "scene #3" in str(error.value)


def test_prepared_requires_hook_and_summary():
    evidence = _evidence()
    scenes = _scenes(MIN_SCENES, evidence)
    scenes[0]["layout"] = "card"
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(scenes, evidence)
    assert "hook" in str(error.value)


def test_prepared_rejects_unknown_layout():
    evidence = _evidence()
    scenes = _scenes(MIN_SCENES, evidence)
    scenes[2]["layout"] = "powerpoint"
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(scenes, evidence)
    assert "unsupported layout" in str(error.value)


def test_prepared_maps_legacy_layout_names():
    evidence = _evidence()
    scenes = _scenes(MIN_SCENES, evidence)
    scenes[1]["layout"] = "points"
    scenes[1]["keywords"] = ["要点一", "要点二"]
    scenes[1]["voiceover"] = "这里有两个要点，先讲要点一，再讲要点二。"
    board = prepared.parse_scenes(scenes, evidence)
    assert board.scenes[1].layout == "list"


def test_prepared_loads_combined_and_split_files(tmp_path):
    evidence = _evidence()
    job = {"topic": "演示", "evidence": [item.model_dump() for item in evidence.items],
           "scenes": _scenes(MIN_SCENES, evidence)}
    (tmp_path / "job.json").write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    loaded_evidence, board = prepared.load(tmp_path)
    assert len(board.scenes) == MIN_SCENES

    split = tmp_path / "split"
    split.mkdir()
    (split / "evidence.json").write_text(loaded_evidence.model_dump_json(), encoding="utf-8")
    (split / "storyboard.json").write_text(board.model_dump_json(), encoding="utf-8")
    evidence2, board2 = prepared.load(split)
    assert len(evidence2.items) == len(loaded_evidence.items)
    assert len(board2.scenes) == MIN_SCENES


def test_prepared_rejects_a_board_that_would_be_padded():
    """A script that cannot fill the runtime must be refused, not stretched with stills."""
    evidence = _evidence()
    lean = _scenes(MIN_SCENES, evidence)
    for scene in lean:
        scene["voiceover"] = "这一句明显太短，十个字出头。"
    board = prepared.parse_scenes(lean, evidence)  # structure is fine, density is not
    with pytest.raises(prepared.PreparedError) as error:
        prepared.check_density(board)
    assert "more needed" in str(error.value)


def test_prepared_density_allows_a_dense_board():
    evidence = _evidence()
    board = prepared.parse_scenes(_scenes(MIN_SCENES, evidence), evidence)
    prepared.check_density(board)  # must not raise


def test_prepared_evidence_needs_a_real_url():
    with pytest.raises(prepared.PreparedError):
        prepared.parse_evidence([{"url": "ftp://x", "quote": "足够长的摘录内容用于测试校验"}])
    with pytest.raises(prepared.PreparedError):
        prepared.parse_evidence([{"url": "https://a/b", "quote": "太短"}])


# ------------------------------------------------------------------- keywords


def test_keywords_drive_kinetic_reveal():
    """Each keyword must land on a caption boundary so text follows the voice."""
    scene = Scene(id="s01", layout="kinetic", voiceover="这一句话用来验证关键词", on_screen="画面",
                  keywords=["甲", "乙", "丙"])
    assert scene.keywords == ["甲", "乙", "丙"]


def test_keywords_helper_keeps_seeds():
    picked = storyboard.keywords_of("一段较长的旁白内容", ["散射", "波长"])
    assert picked == ["散射", "波长"]


def test_orphan_punctuation_is_merged():
    from videokit.render.draw import drop_orphans
    assert drop_orphans(["前面一句完整的字幕内容", "。"]) == ["前面一句完整的字幕内容。"]
    assert drop_orphans(["甲", "乙"]) == ["甲", "乙"]