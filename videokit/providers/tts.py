"""TTS with a spoken form: the voice reads exactly what the caption displays.

Two things used to disagree, and both are fixed here.

* **Text.** The synthesiser was handed the written narration, so `AMD` came out as
  an unintelligible syllable and `重庆` was read with the wrong tone. The spoken
  form comes from `pronounce.py`, which spells names out and pins polyphonic
  characters, while the caption keeps the author's exact text.
* **Cache identity.** The cache key covers the engine, the voice, the rate and the
  spoken text, so changing a pronunciation rule produces new audio instead of
  silently reusing a clip recorded with the old reading.

Two engines are supported behind one signature:

* `voxcpm` — local VoxCPM 1.5 Q8_0 voice cloning (AI voice model, default on cloud).
* `edge` — free, keyless, per-utterance caching.
* `fish` — Fish Audio's hosted Fish Speech models, which take a reference clip for
  the timbre. Same call from CI and from a phone; no local weights, no GPU.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path

from ..config import DEFAULT_TTS_RATE
from ..pronounce import Pronunciation, pronounce

FISH_ENDPOINT = "https://api.fish.audio/v1/tts"


class TTSError(RuntimeError):
    pass


# Per-target locks: a scene repeated verbatim is a real case (a callback line appears
# twice), and two threads must not synthesise it at the same time.
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


def rate_percent(rate: float) -> str:
    """edge-tts takes a percentage delta, so 1.3 becomes "+30%"."""
    return f"{round((rate - 1.0) * 100):+d}%"


def cache_key(text: str, voice: str, rate: float = DEFAULT_TTS_RATE,
              engine: str = "edge", extra: str = "") -> str:
    """Identity of one audio clip: any input that changes the sound changes the key."""
    digest = hashlib.sha256(
        f"{engine}\u0000{voice}\u0000{rate:.3f}\u0000{extra}\u0000{text}".encode()
    ).hexdigest()
    return digest[:24]


def probe_duration(path: Path) -> float:
    """Reads the real decoded duration instead of estimating from character counts."""
    # `-f mp3` matters: the synthesiser writes to a `.part.mp3` file while it works,
    # and ffprobe cannot guess the container from that name, so without an explicit
    # format a perfectly good clip reads as unreadable.
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-f", "mp3", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise TTSError(f"ffprobe could not read duration for {path}") from exc


def _synth_edge(text: str, voice: str, destination: Path, rate: float) -> None:
    import edge_tts

    async def run() -> None:
        communicate = edge_tts.Communicate(text, voice, rate=rate_percent(rate))
        await communicate.save(str(destination))

    asyncio.run(run())


def _synth_fish(text: str, voice: str, destination: Path, rate: float,
                options: dict) -> None:
    """Speaks through Fish Audio's hosted Fish Speech models with a chosen timbre.

    A reference clip selects the voice; without one the account default is used.
    The text is the same spoken form the caption was derived from, so the audio and
    the burned-in line cannot say different things.
    """
    import urllib.error
    import urllib.request

    api_key = str(options.get("api_key") or "")
    if not api_key:
        raise TTSError("Fish Speech 需要 FISH_API_KEY；请填入密钥或把引擎切回 edge")
    payload: dict = {
        "text": text,
        "format": "mp3",
        "mp3_bitrate": 192,
        "chunk_length": 200,
        "normalize": True,
        "references": [],
    }
    reference = options.get("reference") or voice
    if reference and reference not in ("", "default"):
        payload["reference_id"] = reference
    if options.get("model"):
        payload["model"] = options["model"]
    if rate and abs(float(rate) - 1.0) > 0.01:
        # Fish Speech's own pacing control; 1.0 is neutral.
        payload["prosody"] = {"speed": round(float(rate), 3)}
    request = urllib.request.Request(
        str(options.get("endpoint") or FISH_ENDPOINT).rstrip("/"),
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json",
                 "Accept": "audio/mpeg"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=240) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:200]
        raise TTSError(f"Fish Speech HTTP {error.code}：{detail}") from error
    except Exception as error:
        raise TTSError(f"Fish Speech 不可达：{error}") from error
    if len(body) < 1024:
        raise TTSError("Fish Speech 返回了空音频")
    destination.write_bytes(body)


_RR_LOCK = threading.Lock()
_RR_INDEX = 0


def _voxcpm_ports(options: dict) -> list[int]:
    candidates = []
    env_ports = os.environ.get("VIDEOKIT_VOXCPM_PORTS", "").strip()
    if env_ports:
        for piece in env_ports.split(","):
            if piece.strip().isdigit():
                candidates.append(int(piece.strip()))
    for key in ("ports_file", "repo_ports_file"):
        pf = str(options.get(key) or "").strip()
        if pf and Path(pf).is_file():
            try:
                candidates.extend(json.loads(Path(pf).read_text()).get("ports", []))
            except Exception:
                pass
    uniq = []
    for p in candidates:
        if p not in uniq:
            uniq.append(int(p))
    if not uniq:
        raise TTSError("VoxCPM 克隆服务未就绪（无可用端口）；请确认流水线已运行 scripts/voxcpm_setup.py start")
    return uniq


def _synth_voxcpm(text: str, voice: str, destination: Path, rate: float, options: dict) -> None:
    """Synthesises one line via a running local VoxCPM 1.5 server, then applies atempo.

    `voxcpm-server` itself applies `speed` by linear resampling (pitch shift), so we
    ask for speed=1.0 and time-stretch with ffmpeg `atempo` which preserves pitch.
    """
    import urllib.error
    import urllib.request

    ports = _voxcpm_ports(options)
    global _RR_INDEX
    with _RR_LOCK:
        start_idx = _RR_INDEX
        _RR_INDEX = (_RR_INDEX + 1) % len(ports)

    body_bytes = None
    last_err = None
    order = ports[start_idx:] + ports[:start_idx]
    for port in order:
        payload = {
            "model": "voxcpm-1.5",
            "input": text,
            "voice": str(options.get("voice_id") or "narrator"),
            "response_format": "wav",
            "speed": 1.0,
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/audio/speech",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=600) as resp:
                body_bytes = resp.read()
            if body_bytes and len(body_bytes) > 2000:
                break
        except Exception as exc:
            last_err = exc
            print(f"[voxcpm] server {port} error, trying next port: {str(exc)[:160]}", flush=True)
            body_bytes = None
            continue
        break

    if not body_bytes or len(body_bytes) < 2000:
        raise TTSError(f"VoxCPM 合成返回空音频或服务不可达：{last_err}")

    raw = destination.parent / f"{destination.stem}.vox{os.getpid()}{threading.get_ident()}.wav"
    try:
        raw.write_bytes(body_bytes)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw)]
        if rate and abs(float(rate) - 1.0) > 0.01:
            r = float(rate)
            # atempo accepts 0.5..2.0; chain for values outside that.
            while r > 2.0:
                cmd += ["-filter:a", "atempo=2.0"]
                r /= 2.0
            while r < 0.5:
                cmd += ["-filter:a", "atempo=0.5"]
                r /= 0.5
            cmd += ["-filter:a", f"atempo={r:.4f}"]
        cmd += ["-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "192k", str(destination)]
        # Simplify repeated -filter:a flags into a single comma chain
        if cmd.count("-filter:a") > 1:
            clean = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw)]
            filters = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-filter:a"]
            clean += ["-filter:a", ",".join(filters), "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "192k", str(destination)]
            cmd = clean
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if res.returncode != 0 or not destination.exists() or destination.stat().st_size < 1024:
            raise TTSError(f"VoxCPM 音频转码失败：{res.stderr[-240:]}")
    finally:
        raw.unlink(missing_ok=True)


def synthesize(text: str, voice: str, cache_dir: Path, rate: float = DEFAULT_TTS_RATE,
               timeout: int = 90, extra_words: dict[str, str] | None = None,
               engine: str = "edge", options: dict | None = None
               ) -> tuple[Path, float, bool, Pronunciation]:
    """Returns (audio path, duration, cache hit, pronunciation record) for one line.

    The synthesis and the rename happen under a per-target lock. Without it, two
    scenes with the same sentence — a callback line, or a retry overlapping the first
    attempt — write the same temporary file, and whichever returns first probes a
    path the other has just renamed away, which surfaces as a bogus "unreadable
    audio" failure after twenty seconds of work.
    """
    reading = pronounce(text, extra_words)
    spoken = reading.spoken
    cache_dir.mkdir(parents=True, exist_ok=True)
    engine = (engine or "edge").lower()
    if engine == "gpt_sovits":
        engine = "voxcpm"
    if engine not in ("edge", "fish", "voxcpm"):
        raise TTSError(f"Unsupported engine: {engine}; select voxcpm or edge")
    marks = [(span.written_len, span.spoken_len) for span in reading.spans]
    extra = json.dumps(marks, ensure_ascii=False) if marks else ""
    target = cache_dir / f"{cache_key(spoken, voice, rate, engine, extra)}.mp3"

    with _lock_for(str(target)):
        if target.exists() and target.stat().st_size > 1024:
            return target, probe_duration(target), True, reading
        # The temporary name carries the process and thread so a crashed attempt
        # cannot collide with a live one.
        # Built by string, not with_suffix: that helper would treat `.mp3` as the
        # suffix to replace and produce a file ffmpeg cannot identify.
        temp = target.parent / f"{target.stem}.part{os.getpid()}{threading.get_ident()}.mp3"
        last: Exception | None = None
        try:
            strict_clone = engine == "voxcpm" and (options or {}).get("strict_engine", True)
            attempts = 3 if strict_clone else 2
            for attempt in range(attempts):
                try:
                    temp.unlink(missing_ok=True)
                    if engine == "fish":
                        _synth_fish(spoken, voice, temp, rate, options or {})
                    elif engine == "voxcpm":
                        _synth_voxcpm(spoken, voice, temp, rate, options or {})
                    else:
                        _synth_edge(spoken, voice, temp, rate)
                    if temp.exists() and temp.stat().st_size >= 1024:
                        break
                    last = TTSError("TTS produced an empty audio file")
                except TTSError as error:
                    last = error
                    if strict_clone and "需要" in str(error):
                        raise
                except Exception as error:
                    last = error
                if attempt < attempts - 1:
                    import time as _time
                    _time.sleep(1.5 * (attempt + 1))
            if not temp.exists() or temp.stat().st_size < 1024:
                if engine == "voxcpm" and not (options or {}).get("strict_engine", True):
                    # Explicit fallback mode: never silently pretend, log and fall back to edge.
                    print(f"[tts] VoxCPM failed for one line, falling back to edge: {last}", flush=True)
                    temp.unlink(missing_ok=True)
                    _synth_edge(spoken, voice, temp, rate)
                else:
                    raise last if isinstance(last, Exception) else TTSError("TTS produced an empty audio file")
            if not temp.exists() or temp.stat().st_size < 1024:
                raise TTSError("TTS produced an empty audio file")
            duration = probe_duration(temp)
            temp.replace(target)
            return target, duration, False, reading
        finally:
            temp.unlink(missing_ok=True)


def spoken_preview(text: str, extra_words: dict[str, str] | None = None) -> dict:
    """What the voice will actually say, for the settings screen and logs."""
    reading = pronounce(text, extra_words)
    rows = []
    for span in reading.spans:
        rows.append({
            "written": reading.written[span.written_at:span.written_at + span.written_len],
            "spoken": reading.spoken[span.spoken_at:span.spoken_at + span.spoken_len],
        })
    return {"written": reading.written, "spoken": reading.spoken, "changes": rows}