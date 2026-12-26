"""The caption must never disagree with the voice.

Each test here fails on the old implementation and passes only if the caption is a
verbatim slice of the narration. The cases are the ones that actually produced a
wrong subtitle: a long sentence with no punctuation, a name spelled out, a
polyphone read with the wrong tone, and a line long enough that the band used to
drop it.
"""
from __future__ import annotations

import pytest

from videokit.captions import LINE_LIMIT, caption_lines, line_budget, split_verbatim, verify
from videokit.pronounce import pronounce, spoken_text
from videokit.schemas import Caption, Scene, Storyboard, Timeline, TimelineScene
from videokit.timeline import captions_for, check_verbatim, srt

# A 72-character sentence with no punctuation is what broke the old planner: it
# came out as one 72-character caption, the band showed two lines, and the rest of
# the sentence was silently discarded.
RUN_ON = ("这是一个用于测试切分逻辑的很长很长的句子它没有标点符号所以会一直延伸下去"
          "直到超出两行容量为止我们要确认每一个字都不会丢掉")


def test_run_on_sentence_keeps_every_character():
    lines = split_verbatim(RUN_ON)
    assert "".join(line.text for line in lines) == RUN_ON
    assert all(len(line.text) <= LINE_LIMIT for line in lines)
    assert len(lines) > 2, "a long sentence must become several caption lines"


def test_no_line_exceeds_the_band():
    """Nothing is dropped because nothing is longer than the band allows."""
    for text in (RUN_ON, "短句。", "混合 English 与中文的句子，含 RTX 4090 这样的型号名称。",
                 "标点，很多；符号：全都有！真的吗？是的。"):
        for line in split_verbatim(text):
            assert len(line.text) <= LINE_LIMIT + 8, (text, line.text)


def test_lines_reconstruct_narration_exactly():
    samples = [
        "大模型的推理成本，在过去一年下降了两个数量级。",
        "AMD 的锐龙处理器采用了小芯片设计，把多个核心封装在一起。",
        "第一是芯片供给变多；第二是推理框架成熟；第三是模型结构更省算力。",
        "重庆的这家工厂，2024 年出货量增长了 35%，主要供给数据中心。",
    ]
    for text in samples:
        lines = split_verbatim(text)
        assert "".join(line.text for line in lines) == text
        verify(lines, text)  # must not raise


def test_caption_timing_covers_the_scene_without_gaps():
    text = "AMD 的锐龙处理器采用了小芯片设计，把多个核心封装在一起，良率因此更高。"
    captions = captions_for(text, start=12.0, duration=6.0)
    assert captions[0].start == pytest.approx(12.0)
    assert captions[-1].end == pytest.approx(18.0)
    for previous, current in zip(captions, captions[1:]):
        assert current.start == pytest.approx(previous.end)
    assert "".join(caption.text for caption in captions) == text


def test_srt_keeps_the_exact_characters():
    text = "AMD 与 NVIDIA 都在做同一件事：把算力做得更便宜。"
    body = srt(captions_for(text, 0.0, 5.0))
    shown = "".join(line for line in body.splitlines()
                    if line and not line[0].isdigit() and "-->" not in line)
    assert shown == text


def _board(voiceovers: list[str]) -> Storyboard:
    scenes = []
    for index, text in enumerate(voiceovers, start=1):
        layout = "hook" if index == 1 else ("summary" if index == len(voiceovers) else "card")
        scenes.append(Scene(id=f"s{index:02d}", layout=layout, voiceover=text,
                            on_screen=text[:6], evidence_ids=[]))
    return Storyboard(title="t", scenes=scenes)


def test_check_verbatim_flags_a_lost_tail():
    """The regression guard: a caption missing characters is reported, not rendered."""
    source = ["完整的旁白文字不能丢", "第二句话也要完整", "最后收尾的一句话"]
    board = _board(source)
    timeline = Timeline(width=1080, height=1920, duration=9.0, voice="v", scenes=[
        TimelineScene(id=scene.id, layout=scene.layout, start=index * 3,
                      end=(index + 1) * 3, audio="a", background="",
                      captions=[Caption(start=index * 3, end=(index + 1) * 3,
                                        text=scene.voiceover)])
        for index, scene in enumerate(board.scenes)
    ])
    assert check_verbatim(timeline, board) == []

    timeline.scenes[0].captions[0].text = "完整的旁白"       # the tail was dropped
    problems = check_verbatim(timeline, board)
    assert problems and "少了" in problems[0]


def test_amd_is_spelled_out_for_the_voice_but_kept_in_the_caption():
    written = "AMD 的锐龙处理器很省电。"
    reading = pronounce(written)
    assert reading.written == written
    assert "AMD" not in reading.spoken
    assert "A M D" in reading.spoken
    assert "".join(line.text for line in split_verbatim(written)) == written


def test_polyphone_is_pinned_for_the_voice_only():
    written = "重庆的工厂产量增长很快。"
    reading = pronounce(written)
    assert "重庆" in reading.written
    assert "重庆" not in reading.spoken
    assert reading.written != reading.spoken


def test_spoken_index_maps_back_to_written():
    written = "AMD 与 NVIDIA 相比，功耗更低。"
    reading = pronounce(written)
    for index in range(0, len(reading.spoken), 3):
        position = reading.written_index(index)
        assert 0 <= position <= len(reading.written)


def test_acronym_expansion_is_recorded_as_a_span():
    written = "GPU 和 CPU 都是芯片。"
    reading = pronounce(written)
    assert reading.spans, "an expansion must be recorded as a span"
    assert len(reading.spoken) > len(reading.written)


def test_unknown_capitalised_word_is_left_alone():
    written = "这是 Award 奖杯。"
    assert spoken_text(written) == written


def test_caption_band_capacity_is_respected_by_the_planner():
    """The planner is told the real capacity, so it never hands the band an overflow."""

    class FakeLayout:
        width, height = 1080, 1920
        portrait = True
        content_width = 1080 - 2 * 60

        def pt(self, ratio):
            return max(1, int(1080 * ratio * 1.2))

        def px(self, ratio):
            return max(1, int(1080 * ratio))

    budget = line_budget(FakeLayout())
    assert 8 <= budget <= 30
    lines = caption_lines(RUN_ON, budget)
    assert "".join(line.text for line in lines) == RUN_ON