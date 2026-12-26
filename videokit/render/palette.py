"""One palette for every surface: video frames and covers share the same ink.

Keeping the colours here means a cover and a frame cannot drift apart, which is the
difference between a channel and a pile of unrelated images. The values are
deliberately low-chroma: paper and ink carry the content, and the single accent
does the pointing.
"""
from __future__ import annotations

INK = (14, 20, 36)          # body text on paper
PAPER = (247, 244, 237)     # warm off-white, easier on the eye than pure white
ACCENT = (242, 92, 52)      # one loud colour, used for underlines and marks
DEEP = (17, 26, 46)         # ground for the immersive styles
MIST = (158, 174, 202)      # secondary text on the deep ground
MUTED = (104, 114, 134)     # secondary text on paper
NIGHT = (140, 154, 182)     # tertiary text on the deep ground
HAIRLINE = (206, 200, 188)  # 1px rules on paper
WASH = (238, 234, 225)      # panels on paper

__all__ = ["INK", "PAPER", "ACCENT", "DEEP", "MIST", "MUTED", "NIGHT", "HAIRLINE", "WASH"]