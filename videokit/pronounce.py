"""Spoken form vs written form: the voice and the caption must agree exactly.

The defect this module removes is subtitle text that does not match the voice:

* A scene reads `AMD 的锐龙` and the Chinese voice pronounces it as one odd
  word, so the viewer hears something the caption does not say.
* Polyphonic characters are read with the wrong sound (重, 行, 长, 了, 得, 地),
  so `重庆` comes out as zhòngqìng while the caption reads chóngqìng.
* A caption line is dropped when it does not fit its band, so the viewer reads
  less than the narrator says.

Two representations are kept, and only two:

* **Written form** — what the caption shows. It is the author's text, unchanged.
* **Spoken form** — what the synthesiser is asked to say. It is derived from the
  written form by an explicit, reversible substitution table.

Every substitution is recorded as a character-range mapping, so a timestamp that
the engine reports on the spoken text can be projected back onto the written
text. That is how a caption can be timed by the engine and still display the
author's exact characters.

Nothing here guesses. An unknown name is spelled letter by letter only when it is
an all-caps acronym; otherwise it is left alone so a human can add it.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Names that a Chinese voice mispronounces when written in Latin letters. The
# spoken form spells them out so the audio matches the caption's meaning.
ACRONYMS: dict[str, str] = {
    "AMD": "A M D",
    "GPU": "G P U",
    "CPU": "C P U",
    "NPU": "N P U",
    "TPU": "T P U",
    "API": "A P I",
    "SDK": "S D K",
    "LLM": "L L M",
    "SSD": "S S D",
    "HDD": "H D D",
    "USB": "U S B",
    "HDMI": "H D M I",
    "OLED": "O L E D",
    "LCD": "L C D",
    "PCI": "P C I",
    "BIOS": "B I O S",
    "CUDA": "C U D A",
    "HTTP": "H T T P",
    "JSON": "J S O N",
    "FFMPEG": "F F M P E G",
    "NVIDIA": "N V I D I A",
    "TSMC": "T S M C",
    "ASML": "A S M L",
    "ARM": "A R M",
}

# Whole phrases whose reading is wrong unless the characters are pinned. The key
# is the written form; the value is the spoken form. Only genuine homographs.
POLYPHONES: dict[str, str] = {
    # Only words where the wrong reading is plausible. A word that the engine
    # already reads correctly must *not* be listed: substituting a homophone adds
    # a chance of error without removing one, and it makes the pronunciation log
    # noisy enough that a real problem would hide in it.
    "重庆": "虫庆",
    "重启": "虫启",
    "重复": "虫复",
    "重新": "虫新",
    "银行": "银航",
    "行业": "航业",
    "行长": "航长",
    "增长": "增掌",
    "长度": "常度",
    "长按": "常按",
    "角色": "角瑟",
    "还给": "环给",
    "还是": "孩是",
}

# Digits inside a model name are read as digits, not as a quantity.
DIGITS = {"0": "零", "1": "一", "2": "二", "3": "三", "4": "四",
          "5": "五", "6": "六", "7": "七", "8": "八", "9": "九"}

LATIN_RUN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.\-_/+#][A-Za-z0-9]+)*")
# A name followed by a model number, e.g. "RTX 4090" or "PlayStation 5".
MODEL_TAIL = re.compile(r"^\s(\d{2,5}[A-Za-z]{0,3}|[A-Z]\d{2,4})\b")


@dataclass
class Span:
    """One substitution: written[0:written_len] is spoken as spoken_len characters."""

    written_at: int
    written_len: int
    spoken_at: int
    spoken_len: int


@dataclass
class Pronunciation:
    """A written sentence and the exact text the synthesiser is asked to say."""

    written: str
    spoken: str
    spans: list[Span] = field(default_factory=list)

    def written_index(self, spoken_index: int) -> int:
        """Projects a character offset in the spoken text onto the written text.

        Used to time a caption from an engine timestamp: the engine counts
        characters in what it was given to say, the caption counts characters in
        what the author wrote, and this maps one onto the other.
        """
        if spoken_index <= 0:
            return 0
        for span in self.spans:
            if span.spoken_at <= spoken_index < span.spoken_at + span.spoken_len:
                # Inside a spelled-out name: the whole written name is being said.
                return span.written_at
            if spoken_index < span.spoken_at:
                return span.written_at - (span.spoken_at - spoken_index)
        tail = self.spans[-1] if self.spans else None
        if tail is not None:
            shift = tail.spoken_len - tail.written_len
            return min(len(self.written), spoken_index - shift)
        return min(len(self.written), spoken_index)

    def spoken_index(self, written_index: int) -> int:
        """Projects a written offset onto the spoken text, the inverse mapping."""
        if written_index <= 0:
            return 0
        shift = 0
        for span in self.spans:
            if written_index <= span.written_at:
                return written_index + shift
            if written_index < span.written_at + span.written_len:
                return span.spoken_at
            shift += span.spoken_len - span.written_len
        return min(len(self.spoken), written_index + shift)


def _spell_digits(text: str) -> str:
    return "".join(DIGITS.get(char, char) for char in text)


def _acronym(raw: str) -> str | None:
    """Spelling for an all-caps acronym, or None when it is an ordinary word."""
    if raw in ACRONYMS:
        return ACRONYMS[raw]
    letters = re.sub(r"[^A-Za-z]", "", raw)
    # Only treat it as an acronym when it is short and genuinely all caps in the
    # source; "AMD" yes, "Amd" no, "award" no.
    if 2 <= len(letters) <= 6 and raw.isupper():
        spelled = " ".join(letters.upper())
        return spelled
    return None


def pronounce(written: str, extra: dict[str, str] | None = None) -> Pronunciation:
    """Builds the spoken form of one sentence, recording every substitution."""
    source = unicodedata.normalize("NFKC", written or "")
    pieces: list[str] = []
    spans: list[Span] = []
    written_at = 0
    spoken_at = 0
    table = dict(ACRONYMS)
    if extra:
        table.update({key.upper(): value for key, value in extra.items()})

    index = 0
    length = len(source)
    while index < length:
        # 1) A pinned phrase wins over everything, longest match first.
        matched = None
        for phrase in sorted((POLYPHONES.keys() if not extra else list(POLYPHONES) + list(extra)),
                             key=len, reverse=True):
            if source.startswith(phrase, index):
                replacement = extra.get(phrase) if extra and phrase in extra else POLYPHONES.get(phrase)
                if replacement is None:
                    replacement = table.get(phrase.upper())
                if replacement:
                    matched = (phrase, replacement)
                    break
        if matched:
            phrase, replacement = matched
            spans.append(Span(written_at=written_at, written_len=len(phrase),
                              spoken_at=spoken_at, spoken_len=len(replacement)))
            pieces.append(replacement)
            written_at += len(phrase)
            spoken_at += len(replacement)
            index += len(phrase)
            continue

        # 2) A Latin name, optionally followed by a model number.
        run = LATIN_RUN.match(source, index)
        if run:
            raw = run.group(0)
            tail = MODEL_TAIL.match(source, run.end())
            if tail:
                raw = f"{raw} {tail.group(1)}"
            spelled = table.get(raw.upper()) or _acronym(raw)
            if spelled is None and re.search(r"\d", raw):
                # A model number such as 9950X3D: read the digits in Chinese.
                spelled = _spell_digits(raw)
            if spelled is None:
                spelled = raw
            if spelled != raw:
                spans.append(Span(written_at=written_at, written_len=len(raw),
                                  spoken_at=spoken_at, spoken_len=len(spelled)))
            pieces.append(spelled)
            written_at += len(raw)
            spoken_at += len(spelled)
            index += len(raw)
            continue

        # 3) Plain text passes through one character at a time.
        pieces.append(source[index])
        written_at += 1
        spoken_at += 1
        index += 1

    return Pronunciation(written=source, spoken="".join(pieces), spans=spans)


def spoken_text(written: str, extra: dict[str, str] | None = None) -> str:
    """Convenience: just the text to hand the synthesiser."""
    return pronounce(written, extra).spoken


def describe_spans(written: str, extra: dict[str, str] | None = None) -> list[dict]:
    """Readable list of every substitution, for logging and UI."""
    result = pronounce(written, extra)
    rows: list[dict] = []
    for span in result.spans:
        rows.append({
            "written": written[span.written_at:span.written_at + span.written_len],
            "spoken": result.spoken[span.spoken_at:span.spoken_at + span.spoken_len],
        })
    return rows