"""TTS adapter with per-utterance caching. Measures real audio length afterwards."""
from __future__ import annotations

import asyncio
import hashlib
import subprocess
from pathlib import Path


class TTSError(RuntimeError):
    pass


def cache_key(text: str, voice: str) -> str:
    digest = hashlib.sha256(f"{voice}\u0000{text}".encode()).hexdigest()
    return digest[:24]


def probe_duration(path: Path) -> float:
    """Reads the real decoded duration instead of estimating from character counts."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise TTSError(f"ffprobe could not read duration for {path}") from exc


def _synth(text: str, voice: str, destination: Path) -> None:
    import edge_tts

    async def run() -> None:
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(str(destination))

    asyncio.run(run())


def synthesize(text: str, voice: str, cache_dir: Path, timeout: int = 90) -> tuple[Path, float, bool]:
    """Returns (audio path, duration, cache hit) for one utterance."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{cache_key(text, voice)}.mp3"
    if target.exists() and target.stat().st_size > 1024:
        return target, probe_duration(target), True
    temp = target.with_suffix(".part.mp3")
    try:
        _synth(text, voice, temp)
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise TTSError(f"TTS failed: {exc}") from exc
    if not temp.exists() or temp.stat().st_size < 1024:
        temp.unlink(missing_ok=True)
        raise TTSError("TTS produced an empty audio file")
    duration = probe_duration(temp)
    temp.replace(target)
    return target, duration, False
