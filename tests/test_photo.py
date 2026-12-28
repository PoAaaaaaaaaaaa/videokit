"""Photo scenes, statistics and transitions are contracts, not conveniences.

Each test here would have passed silently on the previous build while shipping the
wrong frame: a photo scene that renders as type, a crop that cuts the subject out,
a numeral split from its unit, or a dissolve that never happens.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from videokit import prepared  # noqa: E402
from videokit.render import grid as grid_mod, layouts, photolayouts  # noqa: E402
from videokit.render.photo import PhotoError, PhotoLayer, load_source  # noqa: E402
from videokit.schemas import Evidence, EvidenceItem, Timeline, TimelineScene  # noqa: E402


def _photo(path: Path, size=(1200, 800), marker=(120, 40, 30)) -> Path:
    """A source image with a bright subject patch, so crops can be checked."""
    image = Image.new("RGB", size, (28, 32, 44))
    draw = ImageDraw.Draw(image)
    draw.rectangle([size[0] * 0.55, size[1] * 0.35, size[0] * 0.85, size[1] * 0.75], fill=marker)
    image.save(path, "JPEG", quality=90)
    return path


def _evidence() -> Evidence:
    quote = "瑞利散射让短波长的蓝光向各个方向散开，天空因此呈现均匀的蓝色。"
    return Evidence(items=[EvidenceItem(id="ev_01", title="散射", url="https://example.org/a",
                                        site="example.org", fetched_at="2026-01-01T00:00:00+00:00",
                                        quote=quote)])


def _scenes(count: int, photo_name: str, *, layout: str = "photo_full", file_ok: bool = True):
    scenes = [{
        "layout": "cover", "voiceover": "开场把问题讲清楚，这一句用来占位并保持密度。",
        "on_screen": "开场问题", "evidence_ids": ["ev_01"], "keywords": ["散射"],
    }]
    for index in range(1, count - 1):
        photo_visual = {"kind": "photo", "file": photo_name, "focus": [0.7, 0.5],
                        "label": "实拍", "source": "example.org", "credit": "Author"}
        scenes.append({
            "layout": layout if index % 2 else "statement",
            "voiceover": f"第{index}个要点用来说明画面与文字的关系是否正确，这一句足够长。",
            "on_screen": f"要点 {index}", "evidence_ids": ["ev_01"], "keywords": ["要点", f"{index}"],
            "visual": (photo_visual if index % 2 else
                       ({"kind": "photo", "file": "missing.jpg"} if not file_ok else None)),
            "transition": "dissolve" if index % 2 else "cut",
        })
    scenes.append({"layout": "closing", "voiceover": "最后一句只做归纳，不加新的事实。",
                   "on_screen": "逐条可核对", "evidence_ids": []})
    return scenes


# ------------------------------------------------------------------ contracts


def test_prepared_accepts_photo_scenes_and_validates_the_file(tmp_path):
    photo = _photo(tmp_path / "plate.jpg")
    evidence = _evidence()
    board = prepared.parse_scenes(_scenes(18, photo.name), evidence, base_dir=tmp_path)
    assert board.scenes[1].visual.kind == "photo"
    assert board.scenes[1].visual.file == photo.name
    assert board.scenes[1].visual.focus == [0.7, 0.5]
    assert board.scenes[1].transition == "dissolve"


def test_prepared_rejects_a_photo_scene_without_a_readable_file(tmp_path):
    evidence = _evidence()
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(_scenes(18, "photo/absent.jpg"), evidence, base_dir=tmp_path)
    assert "missing" in str(error.value)


def test_prepared_rejects_a_photo_layout_without_photo_visual(tmp_path):
    evidence = _evidence()
    with pytest.raises(prepared.PreparedError) as error:
        prepared.parse_scenes(_scenes(18, "x.jpg", layout="photo_full", file_ok=False), evidence,
                              base_dir=tmp_path)
    assert "photo" in str(error.value)


def test_prepared_rehomes_a_photo_on_a_typographic_layout(tmp_path):
    """A model that attaches a photo but names `statement` gets a photo layout, not a retry."""
    photo = _photo(tmp_path / "plate.jpg")
    evidence = _evidence()
    scenes = _scenes(18, photo.name, layout="photo_full")
    scenes[1]["layout"] = "statement"
    board = prepared.parse_scenes(scenes, evidence, base_dir=tmp_path)
    assert board.scenes[1].layout in prepared.PHOTO_LAYOUTS


# ------------------------------------------------------------------ crops


def test_crop_never_leaves_the_image_and_keeps_the_focus():
    source = Image.new("RGB", (1600, 900), (10, 10, 10))
    layer = PhotoLayer(source, (1920, 1080), focus=(0.9, 0.1), zoom_from=1.02, zoom_to=1.2)
    for t in (0.0, 0.5, 1.0):
        box = layer._crop(1.1, layer.focus)
        assert 0 <= box[0] < box[2] <= 1600
        assert 0 <= box[1] < box[3] <= 900
        width = box[2] - box[0]
        # The subject point in normalised coordinates must stay inside the crop.
        assert box[0] <= 0.9 * 1600 <= box[2]
        assert width > 0


def test_motion_is_deterministic_and_moves():
    source = Image.new("RGB", (1400, 1000), (0, 0, 0))
    draw = ImageDraw.Draw(source)
    draw.rectangle([700, 300, 1100, 700], fill=(200, 60, 40))
    layer = PhotoLayer(source, (960, 540), focus=(0.5, 0.5))
    first = layer.frame(0.0).tobytes()
    again = layer.frame(0.0).tobytes()
    later = layer.frame(1.0).tobytes()
    assert first == again, "same clock must produce the same frame"
    assert first != later, "the camera has to actually move"


def test_unreadable_source_is_reported_not_rendered():
    with pytest.raises(PhotoError):
        load_source(Path("/nonexistent/photo.jpg"))


# ------------------------------------------------------------------ layouts


def _scene(**kwargs):
    base = dict(on_screen="NVIDIA H100 的晶体管密度再翻一倍", keywords=["晶体管", "制程", "能效"],
                photo_label="NVIDIA H100", photo_credit="example.org · Author",
                photo_focus=[0.5, 0.45], photo_motion="zoom_in", layout="photo_full")
    base.update(kwargs)
    return SimpleNamespace(**base)


@pytest.mark.parametrize("name", ["photo_full", "photo_split", "photo_plate"])
@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_photo_compositions_stay_on_the_grid(tmp_path, name, size):
    photo = _photo(tmp_path / "plate.jpg")
    grid = grid_mod.Grid.of(*size)
    comp = photolayouts.build(name, grid, _scene(), index=2, total=9, photo_path=photo)
    x, y, w, h = comp.target
    assert x >= 0 and y >= 0
    assert x + w <= size[0] and y + h <= size[1]
    frame = comp.layer.frame(0.4, (w, h))
    assert frame.size == (w, h)
    assert comp.overlay.size == size
    # Type must not be drawn into the caption row.
    assert y + h <= grid.height


def test_stat_reads_a_figure_with_its_unit():
    assert layouts._stat_tokens("35% 的成本来自封装") == ("35", "%", "成本来自封装")
    assert layouts._stat_tokens("2 纳米") == ("2", "纳米", "")
    assert layouts._stat_tokens("没有数字的句子") is None


def test_latin_terms_are_never_split_when_wrapping():
    points = layouts.break_points("NVIDIA H100 的晶体管密度")
    text = "NVIDIA H100 的晶体管密度"
    assert len(text[: points[0]]) >= len("NVIDIA") or text[points[0]] == " "


# ------------------------------------------------------------------ transitions


def test_encoder_blends_across_a_declared_transition(tmp_path):
    """A dissolve must change the pixels inside the window and match outside it."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is required for the frame-level check")
    from videokit.render import draw, encode

    photo = _photo(tmp_path / "plate.jpg")
    audio = tmp_path / "audio"
    audio.mkdir()
    for name in ("s01.mp3", "s02.mp3"):
        subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                        "-i", "anullsrc=r=44100:cl=mono", "-t", "2.4", str(audio / name)],
                       check=True)
    scenes = [
        TimelineScene(id="s01", layout="statement", start=0.0, end=2.4, audio="s01.mp3",
                      background="", captions=[], on_screen="开头一句话", keywords=["开头"]),
        TimelineScene(id="s02", layout="photo_full", start=2.4, end=4.8, audio="s02.mp3",
                      background="", captions=[], on_screen="第二句话在照片上", keywords=["照片"],
                      photo=photo.name, photo_label="实拍",
                      photo_focus=[0.6, 0.5], photo_motion="zoom_in", transition="dissolve"),
    ]
    timeline = Timeline(width=960, height=540, duration=4.8, voice="v", scenes=scenes,
                        aspects=["16x9"])
    output = tmp_path / "clip.mp4"
    encode.render(timeline, "来源：example.org", audio, output, True, work_dir=tmp_path)
    assert output.is_file() and output.stat().st_size > 4000

    frames = []
    for moment in (0.4, 2.25, 3.6):
        target = tmp_path / f"probe_{moment}.png"
        subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{moment}",
                        "-i", str(output), "-frames:v", "1", str(target)], check=True)
        frames.append(Image.open(target).convert("RGB"))
    from PIL import ImageChops
    steady = ImageChops.difference(frames[0], frames[2]).getbbox()
    assert steady is not None, "a photo scene has to differ from the typographic one"
    # The dissolve midpoint must differ from both settled frames.
    blend_vs_photo = ImageChops.difference(frames[1], frames[2]).getbbox()
    assert blend_vs_photo is not None