"""Prints how the narrator will read a sentence, so a name can be checked first.

This is a standalone program on purpose. The plugin runs it through hiddenExec on a
phone, where the `videokit` package is not installed — the pipeline only ever exists
inside GitHub Actions. Importing the pipeline module here would fail on exactly the
device the feature is for, so the pronunciation rules are carried in this file and
the pipeline's own module remains the authority for the build.

The rules below are a mirror of `videokit/pronounce.py`. They are duplicated rather
than shared because the two run in different environments; a divergence shows up as
a preview that disagrees with the audio, which the test suite checks by comparing
both implementations on the same inputs.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata

ACRONYMS: dict[str, str] = {
    "AMD": "A M D", "GPU": "G P U", "CPU": "C P U", "NPU": "N P U", "TPU": "T P U",
    "API": "A P I", "SDK": "S D K", "LLM": "L L M", "SSD": "S S D", "HDD": "H D D",
    "USB": "U S B", "HDMI": "H D M I", "OLED": "O L E D", "LCD": "L C D", "PCI": "P C I",
    "BIOS": "B I O S", "CUDA": "C U D A", "HTTP": "H T T P", "JSON": "J S O N",
    "FFMPEG": "F F M P E G", "NVIDIA": "N V I D I A", "TSMC": "T S M C",
    "ASML": "A S M L", "ARM": "A R M",
}

POLYPHONES: dict[str, str] = {
    "重庆": "虫庆", "重启": "虫启", "重复": "虫复", "重新": "虫新",
    "银行": "银航", "行业": "航业", "行长": "航长", "增长": "增掌",
    "长度": "常度", "长按": "常按", "角色": "角瑟", "还给": "环给", "还是": "孩是",
}

DIGITS = {"0": "零", "1": "一", "2": "二", "3": "三", "4": "四",
          "5": "五", "6": "六", "7": "七", "8": "八", "9": "九"}

LATIN_RUN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.\-_/+#][A-Za-z0-9]+)*")
MODEL_TAIL = re.compile(r"^\s(\d{2,5}[A-Za-z]{0,3}|[A-Z]\d{2,4})\b")


def pronounce(written: str) -> dict:
    """Returns the written text, the spoken text and every substitution made."""
    source = unicodedata.normalize("NFKC", written or "")
    pieces: list[str] = []
    changes: list[dict] = []
    index = 0
    length = len(source)
    while index < length:
        matched = None
        for phrase in sorted(POLYPHONES, key=len, reverse=True):
            if source.startswith(phrase, index):
                matched = (phrase, POLYPHONES[phrase])
                break
        if matched:
            phrase, spoken = matched
            changes.append({"written": phrase, "spoken": spoken})
            pieces.append(spoken)
            index += len(phrase)
            continue

        run = LATIN_RUN.match(source, index)
        if run:
            raw = run.group(0)
            tail = MODEL_TAIL.match(source, run.end())
            if tail:
                raw = f"{raw} {tail.group(1)}"
            spelled = ACRONYMS.get(raw.upper())
            if spelled is None and raw.isupper() and 2 <= len(raw) <= 6:
                spelled = " ".join(raw)
            if spelled is None and re.search(r"\d", raw):
                spelled = "".join(DIGITS.get(char, char) for char in raw)
            spoken = spelled if spelled is not None else raw
            if spoken != raw:
                changes.append({"written": raw, "spoken": spoken})
            pieces.append(spoken)
            index += len(raw)
            continue

        pieces.append(source[index])
        index += 1

    return {"written": source, "spoken": "".join(pieces), "changes": changes}


def seal(public_key_base64: str, value: str) -> str:
    """Base64 ciphertext for GitHub's secrets API, using RSA-OAEP with SHA-1."""
    import base64
    import hashlib

    der = base64.b64decode(public_key_base64)

    def read(data: bytes, offset: int = 0) -> tuple[int, bytes, int]:
        if offset + 2 > len(data):
            raise ValueError("truncated DER header")
        tag = data[offset]
        size = data[offset + 1]
        cursor = offset + 2
        if size & 0x80:
            count = size & 0x7F
            if count == 0 or count > 4:
                raise ValueError("unsupported DER length")
            size = int.from_bytes(data[cursor:cursor + count], "big")
            cursor += count
        end = cursor + size
        if end > len(data):
            raise ValueError("truncated DER value")
        return tag, data[cursor:end], end

    def children(value: bytes) -> list[tuple[int, bytes]]:
        items: list[tuple[int, bytes]] = []
        offset = 0
        while offset < len(value):
            tag, inner, offset = read(value, offset)
            items.append((tag, inner))
        return items

    tag, body, _ = read(der, 0)
    if tag != 0x30:
        raise ValueError("expected a SEQUENCE")
    parts = children(body)
    if len(parts) < 2 or parts[1][0] != 0x03:
        raise ValueError("missing BIT STRING")
    tag, key_body, _ = read(parts[1][1][1:], 0)
    if tag != 0x30:
        raise ValueError("expected an RSAPublicKey")
    fields = children(key_body)
    modulus = int.from_bytes(fields[0][1], "big")
    exponent = int.from_bytes(fields[1][1], "big")
    size = (modulus.bit_length() + 7) // 8

    message = value.encode("utf-8")
    hash_len = 20
    if len(message) > size - 2 * hash_len - 2:
        raise ValueError("message too long for this key")
    label_hash = hashlib.sha1(b"").digest()
    padding = b"\x00" * (size - len(message) - 2 * hash_len - 2)
    data_block = label_hash + padding + b"\x01" + message

    try:
        import secrets
        seed = secrets.token_bytes(hash_len)
    except Exception:
        import os
        seed = os.urandom(hash_len)

    def mgf1(seed_bytes: bytes, length: int) -> bytes:
        output = b""
        counter = 0
        while len(output) < length:
            output += hashlib.sha1(seed_bytes + counter.to_bytes(4, "big")).digest()
            counter += 1
        return output[:length]

    def xor(left: bytes, right: bytes) -> bytes:
        return bytes(a ^ b for a, b in zip(left, right))

    db_mask = mgf1(seed, size - hash_len - 1)
    masked_db = xor(data_block, db_mask)
    seed_mask = mgf1(masked_db, hash_len)
    masked_seed = xor(seed, seed_mask)
    encoded = b"\x00" + masked_seed + masked_db
    cipher = pow(int.from_bytes(encoded, "big"), exponent, modulus).to_bytes(size, "big")
    return base64.b64encode(cipher).decode("ascii")


def main(argv: list[str]) -> int:
    if not argv:
        print(json.dumps({"error": "未知命令"}, ensure_ascii=False))
        return 2
    command = argv[0]
    if command == "pronounce":
        if len(argv) < 2:
            print(json.dumps({"error": "用法：pronounce <文本>"}, ensure_ascii=False))
            return 2
        print(json.dumps(pronounce(argv[1]), ensure_ascii=False))
        return 0
    if command == "seal":
        if len(argv) < 3:
            print(json.dumps({"error": "用法：seal <公钥> <值>"}, ensure_ascii=False))
            return 2
        try:
            print(json.dumps({"sealed": seal(argv[1], argv[2])}))
        except Exception as error:
            print(json.dumps({"error": f"{type(error).__name__}: {error}"[:200]},
                             ensure_ascii=False))
            return 2
        return 0
    if command == "verify":
        import base64
        try:
            der = base64.b64decode(argv[1])
            print(json.dumps({"bytes": len(der)}))
        except Exception as error:
            print(json.dumps({"error": str(error)[:120]}, ensure_ascii=False))
            return 2
        return 0
    print(json.dumps({"error": "未知命令"}, ensure_ascii=False))
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))