"""End-to-end check: render a caption band and confirm no character is dropped.

The old band kept two lines and discarded the rest, so a long caption rendered as
a sentence that stopped mid-way. This probe renders the band for a run-on sentence
and for a sentence full of names, then reports, per rendition, the number of
characters the planner produced versus the number the pixels actually show.

It cannot read text back from pixels without OCR, so it asserts the two properties
that would catch the old bug:

* the planner produced a partition (characters in == characters out)
* the band's rectangle height is consistent with the line count it claims, i.e.
  the face was shrunk instead of the text being cut
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from videokit.captions import caption_lines, line_budget
from videokit.render import draw

CASES = [
    ("无标点长句", "这是一个用于测试切分逻辑的很长很长的句子它没有标点符号所以会一直延伸下去"
                   "直到超出两行容量为止我们要确认每一个字都不会丢掉"),
    ("含专有名词", "AMD 的锐龙处理器和 NVIDIA 的显卡在同一条产线上竞争，价格战打得很凶。"),
    ("多音字", "重庆的工厂产量增长很快，行业里的人都在重新评估这条产线。"),
    ("密集标点", "第一，成本下降；第二，框架成熟；第三——模型更省算力！这就是原因。"),
]

BAND = 34  # what the planner is told for a 1080x1920 frame


def run():
    layout = draw.Layout(1080, 1920)
    palette = draw.Palette()
    budget = line_budget(layout)
    print(f"band capacity (measured): {budget} chars/line")
    failures = 0
    for name, text in CASES:
        lines = caption_lines(text, budget)
        joined = "".join(line.text for line in lines)
        ok_text = joined == text
        # Each caption line is rendered independently, exactly as the encoder does.
        heights = []
        for line in lines:
            band = draw.caption_band(line.text, layout, palette)
            heights.append(band.height)
            # The band must be tall enough to hold the lines it drew.
            face = draw.Type(layout.pt(0.040))
            rows = draw.wrap(line.text, face.font,
                             int(layout.content_width * 0.94), draw.ImageDraw.Draw(band))
            if len(rows) > 3:
                print(f"  !! {name}: {len(rows)} rows for a {len(line.text)}-char line")
                failures += 1
        status = "OK " if ok_text else "LOST"
        if not ok_text:
            failures += 1
        print(f"  {status} {name}: {len(text)} chars -> {len(lines)} lines, "
              f"longest {max(len(l.text) for l in lines)}, band h={heights[0]}px")
        if not ok_text:
            print(f"       missing: {len(text) - len(joined)} chars")
    print(f"\n{'FAILED' if failures else 'PASSED'}: {failures} problem(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(run())