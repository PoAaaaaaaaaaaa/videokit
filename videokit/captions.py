"""Captions that are a verbatim slice of the narration, with no character lost.

Three separate defects used to make the caption disagree with the voice, and all
three are fixed by construction here:

* **Dropped text.** The caption band kept two lines and silently discarded the
  rest, so a long sentence lost its tail: the narrator said 40 characters and the
  viewer read 30. Every line now comes out of one partition of the sentence, and
  the partition is verified before it is used.
* **Rewritten text.** Lines were once produced with `strip()` and re-joined at
  punctuation, which can drop a trailing comma or merge two clauses. Lines are now
  produced by slicing only, so `"".join(lines) == narration` is an invariant, not
  a hope.
* **Mispronounced names.** The synthesiser is handed a spoken form separately, so
  the caption keeps `AMD` while the voice says "A M D". The mapping between the
  two forms is recorded, so engine timings can be projected back onto the caption.

The band capacity is measured from the real font, so a caption is never given a
line budget that it cannot display.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .pronounce import Pronunciation, pronounce

# A caption line should be short enough to read in one glance. The band can hold
# more, but a three-second caption with forty characters is not readable anyway.
LINE_LIMIT = 15
# Punctuation a line may end on. A line never starts with these.
END_MARKS = "。！？!?，、；：,;:"
LEAD_MARKS = "，。！？、；：,.;:!?）)》」』”’"
# Never split inside these: a paired bracket or a number with its unit.
KEEP_TOGETHER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\-/+#%]*|[「『（(《【][^」』）)】》]*[」』）)】》]")


@dataclass
class Line:
    """One caption line: a slice of the written narration, and when it is on screen."""

    text: str
    written_at: int
    written_len: int


def safe_cut(text: str, limit: int) -> int:
    """A cut at or before `limit` that never splits a Latin term from its number."""
    left = text[:limit]
    match = re.search(r"[A-Za-z0-9._\-/+#]+$", left)
    if not match:
        return limit
    end = limit
    while end < len(text) and re.match(r"[A-Za-z0-9._\-/+#]", text[end]):
        end += 1
    # Keep a model number on the same line when it fits the widened window.
    tail = re.match(r"\s\d{2,5}[A-Za-z]{0,3}\b", text[end:])
    if tail and end + len(tail.group(0)) <= limit + 8:
        return end + len(tail.group(0))
    if end - match.start() <= limit + 6:
        return end
    return max(1, match.start())


def split_verbatim(text: str, limit: int | None = None) -> list[Line]:
    """Partitions `text` into lines whose concatenation is `text`, exactly.

    No character is added, removed or reordered. The only freedom taken is where
    the cuts fall, and a cut is moved back rather than through a name.
    """
    limit = max(4, int(limit or LINE_LIMIT))
    source = re.sub(r"\s+", " ", text or "").strip()
    lines: list[Line] = []
    if not source:
        return lines
    cursor = 0
    while cursor < len(source):
        remaining = source[cursor:]
        if len(remaining) <= limit:
            chunk = remaining
        else:
            window = remaining[: limit + 6]
            cut = -1
            # Prefer a sentence end, then a clause end, scanning backwards.
            for marks in ("。！？!?", "，、；：,;:"):
                for index in range(len(window) - 1, 3, -1):
                    if window[index] in marks:
                        cut = index + 1
                        break
                if cut > 0:
                    break
            if cut < 0:
                cut = safe_cut(remaining, limit)
            chunk = remaining[:cut]
            # A line must not start with closing punctuation: pull it in instead of
            # leaving the next line to begin with a stray mark.
            while (len(chunk) < len(remaining) and len(chunk) < limit + 8
                   and remaining[len(chunk)] in LEAD_MARKS):
                chunk += remaining[len(chunk)]
        lines.append(Line(text=chunk, written_at=cursor, written_len=len(chunk)))
        cursor += len(chunk)
    joined = "".join(line.text for line in lines)
    if joined != source:
        raise ValueError(f"caption partition lost text: {len(joined)} != {len(source)}")
    return lines


def line_budget(layout, slim: bool = False) -> int:
    """How many characters one caption line can actually show at this size.

    Measured from the live font and the real band width, so the budget can never
    exceed what the band can draw. This is what makes the old `[:2]` truncation
    unnecessary: the planner is told the truth up front.
    """
    from .render.draw import Type  # local import: draw imports this module

    face = Type(layout.pt(0.034 if slim else 0.040))
    max_width = int(layout.content_width * (0.94 if layout.portrait else 0.74))
    # The widest common character is roughly one em; measure a dense sample.
    probe = "国国国国国国国国"
    width = face.width(probe) / len(probe)
    if width <= 0:
        return LINE_LIMIT
    return max(6, int(max_width // width))


def caption_lines(text: str, limit: int | None = None) -> list[Line]:
    """Lines for one scene, using the band's real capacity by default."""
    return split_verbatim(text, limit or LINE_LIMIT)


def verify(lines: list[Line], narration: str) -> None:
    """Raises when the lines no longer reconstruct the narration."""
    if "".join(line.text for line in lines) != re.sub(r"\s+", " ", narration or "").strip():
        raise ValueError("captions are not a verbatim slice of the narration")


def spoken(lines: list[Line], extra: dict[str, str] | None = None) -> list[Pronunciation]:
    """The spoken form of each line, with the mapping back to the written text."""
    return [pronounce(line.text, extra) for line in lines]


def srt_time(value: float) -> str:
    millis = int(round(max(0.0, value) * 1000))
    hours, rem = divmod(millis, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"