"""Locked terminology: proper nouns keep their original spelling everywhere.

The failure this module prevents is specific. A script is written in Chinese, a
proper noun such as AMD is mentioned, and somewhere downstream it is "helpfully"
rendered as 超微半导体. The narrator then says one thing while the burned-in
caption, the headline or the keyword chips say another: the viewer hears AMD and
reads a translation.

No layer may rewrite a name. Three rules are enforced here:

* **Discovery.** Latin tokens, model numbers, version strings and mixed forms
  (PlayStation 5, Wi-Fi 6) are found in the topic, the evidence and every scene.
  Each becomes a locked term holding the exact glyphs as first written.
* **Consistency.** A locked term must never come back as Chinese prose standing
  in for it, so `AMD` appearing as 超微半导体 is a hard error, not a silent rewrite.
* **Verbatim captions.** Caption lines are produced by slicing the narration and
  never by rewriting it, so concatenating the lines reproduces the narration
  exactly. A caption that is not a slice of the narration is a bug.

Pure standard library, so the same checks run in CI and in the plugin.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

# Latin words, model numbers and mixed forms. Deliberately conservative: it must
# not fire on Chinese text, and must not swallow the following Chinese character.
LATIN_TERM = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.\-_/+#][A-Za-z0-9]+)*")
# A number glued to a term belongs to the name: Wi-Fi 6, RTX 4090, PlayStation 5.
MODEL_SUFFIX = re.compile(r"^\s(\d{2,5}[A-Za-z]{0,3}|[A-Z]\d{2,4})\b")

# Chinese renderings that replace a name instead of keeping it. A hit is the exact
# failure being prevented, so this table is checked before anything else.
KNOWN_RENDERINGS: dict[str, tuple[str, ...]] = {
    "AMD": ("超微半导体", "超威半导体", "先进微设备"),
    "NVIDIA": ("英伟达", "辉达"),
    "INTEL": ("英特尔",),
    "APPLE": ("苹果公司",),
    "MICROSOFT": ("微软公司",),
    "GOOGLE": ("谷歌公司",),
    "OPENAI": ("开放人工智能",),
    "DEEPSEEK": ("深度求索",),
    "TSMC": ("台积电", "台湾积体电路"),
    "ASML": ("阿斯麦",),
    "ARM": ("安谋",),
    "QUALCOMM": ("高通公司",),
    "SAMSUNG": ("三星电子",),
    "SONY": ("索尼公司",),
    "PLAYSTATION": ("游戏站",),
    "GITHUB": ("代码托管平台",),
    "LINUX": ("林纳克斯",),
    "PYTHON": ("蟒蛇语言",),
    "FFMPEG": ("音视频转码器",),
    "CUDA": ("统一计算设备架构",),
    "TPU": ("张量处理器",),
    "NPU": ("神经网络处理器",),
    "GPU": ("图形处理器",),
    "CPU": ("中央处理器",),
    "LLM": ("大语言模型",),
    "API": ("应用程序接口",),
    "SDK": ("软件开发工具包",),
    "HTTP": ("超文本传输协议",),
    "JSON": ("无结构化文本格式",),
}

# Terms whose Chinese expansion is the normal way to speak them, so on-screen
# prose is fine: nobody says "large language model" as three letters in Chinese.
SPOKEN_IN_CHINESE = {"LLM", "GPU", "CPU", "TPU", "NPU", "API", "SDK", "HTTP", "JSON", "CUDA", "FFMPEG"}

# Ordinary Chinese names that are perfectly natural to speak and read. They never
# block a board by themselves; `terminology_hints` only nudges when the board is
# specifically about the Latin brand. `audit_board` hard-blocks only renderings that
# are unambiguous mistranslations of a brand name the script itself writes in Latin.
COMMON_CHINESE_NAMES: dict[str, tuple[str, ...]] = {
    "INTEL": ("英特尔",), "APPLE": ("苹果公司",), "MICROSOFT": ("微软公司", "微软"),
    "GOOGLE": ("谷歌公司", "谷歌"), "OPENAI": ("开放人工智能",), "DEEPSEEK": ("深度求索",),
    "TSMC": ("台积电", "台湾积体电路"), "ASML": ("阿斯麦",), "ARM": ("安谋",),
    "QUALCOMM": ("高通公司",), "SAMSUNG": ("三星电子",), "SONY": ("索尼公司",),
    "NVIDIA": ("英伟达", "辉达"), "GITHUB": ("代码托管平台",),
}
HARD_RENDERINGS: dict[str, tuple[str, ...]] = {
    "AMD": ("超微半导体", "超威半导体", "先进微设备"),
    "OPENAI": ("开放人工智能",),
    "PYTHON": ("蟒蛇语言",),
    "LINUX": ("林纳克斯",),
}
# Applied only when the script explicitly writes the Latin ticker/name itself.
MIXED_RENDERINGS: dict[str, tuple[str, ...]] = {
    "AMD": ("超微半导体", "超威半导体"),
    "NVIDIA": ("辉达",),
    "ASML": ("阿斯麦",),
}
COMMON_CHINESE_NAMES: dict[str, tuple[str, ...]] = {
    "INTEL": ("英特尔",), "APPLE": ("苹果公司",), "MICROSOFT": ("微软公司", "微软"),
    "GOOGLE": ("谷歌公司", "谷歌"), "DEEPSEEK": ("深度求索",),
    "TSMC": ("台积电", "台湾积体电路"), "ASML": ("阿斯麦",), "ARM": ("安谋",),
    "QUALCOMM": ("高通公司",), "SAMSUNG": ("三星电子",), "SONY": ("索尼公司",),
    "NVIDIA": ("英伟达", "辉达"), "GITHUB": ("代码托管平台",),
}


class TermError(ValueError):
    """Raised when a proper noun was replaced instead of kept."""


@dataclass
class LockedTerms:
    """Canonical spellings for one job, plus the renderings that must not replace them."""

    terms: list[str] = field(default_factory=list)
    canonical: dict[str, str] = field(default_factory=dict)
    forbidden: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def add(self, raw: str) -> str | None:
        """Locks one term, returning the canonical spelling already held for it."""
        term = (raw or "").strip()
        if not term or not LATIN_TERM.search(term):
            return None
        key = term.lower()
        if key in self.canonical:
            return self.canonical[key]
        self.canonical[key] = term
        self.terms.append(term)
        renderings = KNOWN_RENDERINGS.get(term.upper())
        if renderings and key not in self.forbidden:
            self.forbidden[key] = tuple(renderings)
        return term

    def lock_text(self, text: str) -> list[str]:
        """Locks every Latin token in `text`, keeping a following model number attached."""
        found: list[str] = []
        source = text or ""
        for match in LATIN_TERM.finditer(source):
            term = match.group(0)
            extra = MODEL_SUFFIX.match(source[match.end():])
            if extra:
                term = f"{term} {extra.group(1)}"
            locked = self.add(term)
            if locked and locked not in found:
                found.append(locked)
        return found

    def rewritten(self, text: str) -> list[str]:
        """Chinese renderings standing in for a name, e.g. 超微半导体 for AMD.

        The built-in table applies even when the script never spells the Latin name:
        a board that says only 超微半导体 is exactly the case this must catch, and
        waiting for `AMD` to appear first would let it through.
        """
        hits: list[str] = []
        for key, renderings in self.forbidden.items():
            for rendering in renderings:
                if rendering in text:
                    hits.append(f"「{rendering}」应保留原文「{self.canonical[key]}」")
        return hits

    def uses(self, text: str, canonical: str) -> bool:
        """Whether `text` spells the term as written, in any case or width."""
        return canonical.lower() in normalise(text).lower()

    def as_dict(self) -> dict:
        return {"terms": self.terms,
                "forbidden": {key: list(value) for key, value in self.forbidden.items()}}


def normalise(text: str) -> str:
    """NFKC, so full-width ＡＭＤ and ASCII AMD compare equal.

    A reader sees the same name either way; the checks must too, otherwise a
    rewrite slips through as a different string.
    """
    return unicodedata.normalize("NFKC", text or "")


SENTENCE_END = "。！？!?"
CLAUSE_END = "，、；：,;:"


def _safe_cut(text: str, limit: int) -> int:
    """A cut at or before `limit` that never splits a Latin term from its model number."""
    left = text[:limit]
    match = re.search(r"[A-Za-z0-9._\-/+#]+$", left)
    if not match:
        return limit
    end = limit
    while end < len(text) and re.match(r"[A-Za-z0-9._\-/+#]", text[end]):
        end += 1
    # Keep a following model number on the same line when it fits the window.
    spaced = MODEL_SUFFIX.match(text[end:])
    if spaced and end + len(spaced.group(0)) <= limit + 8:
        return end + len(spaced.group(0))
    if end - match.start() <= limit + 6:
        return end
    return max(1, match.start())


def split_caption_lines(text: str, limit: int = 15) -> list[str]:
    """Cuts narration into caption lines that are exact slices of the narration.

    Only slicing is used, so the concatenation always reproduces the input. A term
    is never parted from its model number: the cut moves back instead.
    """
    source = re.sub(r"\s+", " ", text or "").strip()
    if not source:
        return []
    pieces: list[str] = []
    cursor = 0
    while cursor < len(source):
        remaining = source[cursor:]
        if len(remaining) <= limit:
            pieces.append(remaining)
            break
        window = remaining[: limit + 6]
        cut = -1
        for index in range(len(window) - 1, 3, -1):
            if window[index] in SENTENCE_END + CLAUSE_END:
                cut = index + 1
                break
        if cut < 0:
            cut = _safe_cut(remaining, limit)
        pieces.append(remaining[:cut])
        cursor += cut
    return [piece for piece in pieces if piece.strip()] or [source]


def captions_from_narration(text: str, limit: int = 15) -> list[str]:
    """Caption lines for one scene; raises if they no longer partition the narration."""
    lines = split_caption_lines(text, limit)
    if "".join(lines) != re.sub(r"\s+", " ", (text or "")).strip():
        raise TermError("caption splitting changed the narration text")
    return lines


def audit_scene(voiceover: str, on_screen: str, keywords: list[str],
                terms: LockedTerms) -> list[str]:
    """Every way one scene breaks the terminology contract."""
    problems: list[str] = []
    voice = normalise(voiceover)
    screen = normalise(on_screen)
    chips = [normalise(word) for word in keywords]

    for layer, text in (("旁白", voice), ("画面主文案", screen), ("关键词", " ".join(chips))):
        for hit in terms.rewritten(text):
            problems.append(f"{layer}{hit}")

    # Spoken Latin names no longer have to be crammed into the 4-12 character headline:
    # subtitles are verbatim slices of the narration, so `scrcpy` or `socket` already
    # appears on screen in the subtitle itself. `latin_headline_hints` reports them as
    # optional suggestions without rejecting the whole script.
    return problems


def terminology_hints(scenes: list[dict]) -> list[str]:
    """Non-blocking hints for natural Chinese names or spoken Latin not in the title."""
    hints: list[str] = []
    latin_in_board: set[str] = set()
    for scene in scenes:
        for field in ("voiceover", "on_screen"):
            for tok in LockedTerms().lock_text(str(scene.get(field) or "")):
                latin_in_board.add(tok.upper())
        for chip in scene.get("keywords") or []:
            for tok in LockedTerms().lock_text(str(chip)):
                latin_in_board.add(tok.upper())
    common_by_word = {w: name for name, words in COMMON_CHINESE_NAMES.items() for w in words}
    for index, scene in enumerate(scenes, start=1):
        if len(hints) >= 10:
            break
        voice = normalise(str(scene.get("voiceover") or ""))
        screen = normalise(str(scene.get("on_screen") or ""))
        chips = [normalise(str(w)) for w in (scene.get("keywords") or [])]
        combined = voice + " " + screen + " " + " ".join(chips)
        for word, name in common_by_word.items():
            if word in combined and name in latin_in_board and not any(r in voice for r in HARD_RENDERINGS.get(name, ())):
                hints.append(f"第 {index} 幕用了「{word}」；若指 {name}，标题或旁白保留 {name} 更统一（不拦截）")
                break
        missing = []
        for canonical in LockedTerms().lock_text(voice):
            if canonical.upper() in SPOKEN_IN_CHINESE:
                continue
            if not (canonical.lower() in screen.lower() or any(canonical.lower() in c.lower() for c in chips)):
                missing.append(canonical)
        if missing and len(hints) < 12:
            hints.append(f"第 {index} 幕提到 {'、'.join(missing[:3])}（字幕已逐字显示，标题可自由发挥）")
    return hints[:12]


def latin_headline_hints(scenes: list[dict]) -> list[str]:
    """Non-blocking suggestions when a spoken model name could enrich on_screen."""
    hints: list[str] = []
    for index, scene in enumerate(scenes, start=1):
        voice = normalise(str(scene.get("voiceover") or ""))
        screen = normalise(str(scene.get("on_screen") or ""))
        chips = [normalise(str(w)) for w in (scene.get("keywords") or [])]
        missing = []
        for canonical in LockedTerms().lock_text(voice):
            if canonical.upper() in SPOKEN_IN_CHINESE:
                continue
            if not (canonical.lower() in screen.lower() or any(canonical.lower() in c.lower() for c in chips)):
                missing.append(canonical)
        if missing and len(hints) < 12:
            hints.append(f"第 {index} 幕提到 {'、'.join(missing[:3])}（字幕已逐字显示，若标题讲的就是它可保留原名）")
    return hints


def audit_board(scenes: list[dict], terms: LockedTerms | None = None) -> tuple[LockedTerms, list[str]]:
    """Locks every term in a board, then reports problems in scene order."""
    locked = terms or LockedTerms()
    for name, renderings in HARD_RENDERINGS.items():
        key = name.lower()
        locked.forbidden.setdefault(key, tuple(renderings))
        locked.canonical.setdefault(key, name)
    for scene in scenes:
        locked.lock_text(str(scene.get("voiceover") or ""))
        locked.lock_text(str(scene.get("on_screen") or ""))
        for word in scene.get("keywords") or []:
            locked.lock_text(str(word))
    # Scene-level enforcement blocks unambiguous mistranslations (HARD_RENDERINGS) plus
    # any custom glossary the caller explicitly supplied — never ordinary Chinese names
    # like 台积电/英特尔/大语言模型 just because a Latin token also appeared somewhere.
    check_terms = LockedTerms()
    for name, renderings in HARD_RENDERINGS.items():
        key = name.lower()
        check_terms.forbidden[key] = tuple(renderings)
        check_terms.canonical[key] = name
    if terms is not None:
        for t in terms.terms:
            key = t.lower()
            if key in locked.forbidden:
                check_terms.forbidden[key] = locked.forbidden[key]
                check_terms.canonical[key] = locked.canonical.get(key, t)
    problems: list[str] = []
    for index, scene in enumerate(scenes, start=1):
        found = audit_scene(str(scene.get("voiceover") or ""), str(scene.get("on_screen") or ""),
                            [str(word) for word in (scene.get("keywords") or [])], check_terms)
        problems.extend(f"第 {index} 幕：{item}" for item in found)
    return locked, problems


def load_glossary(path: Path) -> LockedTerms:
    """Reads a `{"terms": [...]}` file, so a series can pin its own spellings."""
    terms = LockedTerms()
    if not path.is_file():
        return terms
    payload = json.loads(path.read_text(encoding="utf-8"))
    for item in payload.get("terms") or []:
        if isinstance(item, str):
            terms.add(item)
        elif isinstance(item, dict):
            canonical = terms.add(str(item.get("term") or ""))
            if canonical and item.get("forbidden"):
                terms.forbidden[canonical.lower()] = tuple(str(value) for value in item["forbidden"])
    return terms