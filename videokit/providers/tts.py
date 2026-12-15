"""TTS adapter with per-utterance caching. Measures real audio length afterwards.

Two engines, selected by `VIDEOKIT_TTS_ENGINE`:

  voxcpm  Local VoxCPM 1.5 Q8_0 through the bundled ggml binary. This is the engine the
          user approved by ear: measured against their reference clip it lands at 2198 Hz
          spectral centroid versus 2122 Hz for the source, where the previous ZipVoice
          path sat at 2457 Hz — that brightness is the "electric" timbre they rejected.
          It needs a 1 GB model and a musl-linked binary, so it only exists on the device.

  edge    edge-tts. Still the cloud path: the Actions runner has no VoxCPM model, and
          pulling 1 GB per build to synthesise 40-character lines would cost more than the
          whole video render. Falls back here whenever VoxCPM is not installed.

The engine is logged on every first synthesis, because silently producing a different
voice than the one the user chose is the failure mode that matters here.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import shlex
import subprocess
from pathlib import Path

from ..config import DEFAULT_TTS_RATE

# Installed by the device build; overridable so tests and CI can point elsewhere.
VOXCPM_DIR = Path(
    os.environ.get("VIDEOKIT_VOXCPM_DIR")
    or "/data/user/0/app.operit/files/voicekit/voxcpm"
)
VOXCPM_TIMEOUT = int(os.environ.get("VIDEOKIT_VOXCPM_TIMEOUT", "900"))


class TTSError(RuntimeError):
    pass


def rate_percent(rate: float) -> str:
    """edge-tts takes a percentage delta, so 1.3 becomes "+30%"."""
    return f"{round((rate - 1.0) * 100):+d}%"


def cache_key(text: str, voice: str, rate: float = DEFAULT_TTS_RATE) -> str:
    """Rate is part of the key: audio synthesised at another speed must not be reused."""
    digest = hashlib.sha256(f"{voice}\u0000{rate:.2f}\u0000{text}".encode()).hexdigest()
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


# --------------------------------------------------------------------------- VoxCPM


def voxcpm_available() -> bool:
    """True only when the binary AND the weights are both present.

    Checking one without the other would report the engine as usable and then fail after
    the model load, which is minutes of wasted work per utterance.

    `VIDEOKIT_VOXCPM_ENABLED=0` forces this off. A runner mounts a shared filesystem, so
    path probing alone can find a model that the build must not actually use; the switch
    makes that a decision instead of an accident.
    """
    if (os.environ.get("VIDEOKIT_VOXCPM_ENABLED") or "1").strip() == "0":
        return False
    binary = VOXCPM_DIR / "build" / "voxcpm_tts"
    model = VOXCPM_DIR / "voxcpm1.5-q8_0-audiovae-f16.gguf"
    return binary.is_file() and model.is_file()


def _voxcpm_reference() -> tuple[Path, str]:
    """Locates the reference clip and its transcript.

    VoxCPM conditions on both, so a missing transcript is fatal rather than optional:
    without it the model produces a generic voice and the clone silently stops matching
    the user's recording.
    """
    clip = Path(os.environ.get("VIDEOKIT_VOXCPM_REF") or VOXCPM_DIR / "ref.wav")
    if not clip.is_file():
        raise TTSError(f"VoxCPM reference clip missing: {clip}")
    text = os.environ.get("VIDEOKIT_VOXCPM_REF_TEXT", "").strip()
    if not text:
        sidecar = clip.with_suffix(".txt")
        if sidecar.is_file():
            text = sidecar.read_text(encoding="utf-8").strip()
    if not text:
        raise TTSError(
            f"VoxCPM needs the reference transcript; write it to {clip.with_suffix('.txt')} "
            "or set VIDEOKIT_VOXCPM_REF_TEXT"
        )
    return clip, text


def _synth_voxcpm(text: str, rate: float, destination: Path) -> None:
    """Runs the local binary, then trims speed with ffmpeg if a rate was requested.

    VoxCPM has no speed control of its own. Resampling the finished file keeps the timbre
    (it is a resample, not a re-synthesis), and the alternative — re-running inference —
    costs ~100 s per attempt for the same result.
    """
    clip, ref_text = _voxcpm_reference()
    binary = VOXCPM_DIR / "build" / "voxcpm_tts"
    model = VOXCPM_DIR / "voxcpm1.5-q8_0-audiovae-f16.gguf"
    raw = destination.with_name(destination.stem + ".raw.wav")

    env = dict(os.environ)
    # The binary links musl and finds its ggml siblings through this path; without it the
    # loader reports the ggml libraries as missing rather than as an env problem.
    env["LD_LIBRARY_PATH"] = str(VOXCPM_DIR / "build") + (
        ":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else ""
    )
    # Seed is fixed so a rebuild of the same script yields the same take. Unfixed, the
    # upstream default seeds from random_device and the same line drifts between runs.
    cmd = [
        str(binary),
        "--model-path", str(model),
        "--prompt-audio", str(clip),
        "--prompt-text", ref_text,
        "--text", text,
        "--output", str(raw),
        "--backend", "cpu",
        "--threads", os.environ.get("VIDEOKIT_VOXCPM_THREADS", "6"),
        "--inference-timesteps", os.environ.get("VIDEOKIT_VOXCPM_STEPS", "10"),
        "--cfg-value", os.environ.get("VIDEOKIT_VOXCPM_CFG", "2.0"),
        "--seed", os.environ.get("VIDEOKIT_VOXCPM_SEED", "1234"),
    ]
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=VOXCPM_TIMEOUT, env=env,
    )
    if result.returncode != 0 or not raw.is_file() or raw.stat().st_size < 1024:
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-6:]
        raw.unlink(missing_ok=True)
        raise TTSError("VoxCPM failed: " + " | ".join(tail))

    try:
        if abs(rate - 1.0) < 0.01:
            if destination.suffix.lower() != ".wav":
                # Caller asked for MP3 but inference produced WAV; convert so the file
                # extension always matches the bytes inside it.
                subprocess.run(
                    ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw),
                     "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "192k",
                     str(destination)],
                    capture_output=True, text=True, timeout=300, check=True,
                )
                raw.unlink(missing_ok=True)
            else:
                raw.replace(destination)
        else:
            # atempo is a time-stretch that preserves pitch, which is what "faster
            # narration" means; plain resampling would raise the pitch instead.
            subprocess.run(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw),
                 "-filter:a", f"atempo={rate:.3f}", "-ar", "44100",
                 "-codec:a", "libmp3lame", "-b:a", "192k", str(destination)],
                capture_output=True, text=True, timeout=300, check=True,
            )
            raw.unlink(missing_ok=True)
    except subprocess.CalledProcessError as exc:
        raw.unlink(missing_ok=True)
        raise TTSError(f"VoxCPM post-processing failed: {exc.stderr[-300:]}") from exc

    # The caller decides the container; make the suffix describe what is actually there.
    actual = destination.suffix.lower()
    header = destination.read_bytes()[:12]
    if header[8:12] == b"WAVE" and actual != ".wav":
        raise TTSError(f"container mismatch: WAV bytes written to {destination.name}")
    if header[:3] == b"ID3" and actual != ".mp3":
        raise TTSError(f"container mismatch: MP3 bytes written to {destination.name}")


# ----------------------------------------------------------------------------- edge


def _synth(text: str, voice: str, destination: Path, rate: float) -> None:
    import edge_tts

    async def run() -> None:
        communicate = edge_tts.Communicate(text, voice, rate=rate_percent(rate))
        await communicate.save(str(destination))

    asyncio.run(run())


# ------------------------------------------------------------------------- dispatch


def active_engine() -> str:
    """Resolves the requested engine, degrading to edge when VoxCPM is not installed.

    Returning the *resolved* engine (not the requested one) lets the caller log what
    actually produced the audio instead of what was hoped for.
    """
    requested = (os.environ.get("VIDEOKIT_TTS_ENGINE") or "").strip().lower()
    if requested in ("voxcpm", "gpt_sovits", "local"):
        return "voxcpm" if voxcpm_available() else "edge"
    # Unset is ambiguous: on the phone the installed clone is the intended voice, while a
    # runner has nothing to clone with. Resolving on availability keeps both honest and
    # avoids the silent case where a user installs the model and still hears edge.
    if not requested:
        return "voxcpm" if voxcpm_available() else "edge"
    return "edge"


def synthesize(text: str, voice: str, cache_dir: Path, rate: float = DEFAULT_TTS_RATE,
               timeout: int = 90) -> tuple[Path, float, bool]:
    """Returns (audio path, duration, cache hit) for one utterance at `rate`."""
    engine = active_engine()
    # The engine belongs in the key: switching engines must not replay the old voice out
    # of the cache, which would look exactly like the setting being ignored.
    # VoxCPM writes a 24 kHz WAV; the pipeline keeps audio as MP3 elsewhere, and mixing
    # containers breaks downstream probes, so normalise here.
    suffix = ".wav" if engine == "voxcpm" and abs(rate - 1.0) < 0.01 else ".mp3"
    key = cache_key(text, f"{engine}:{voice}", rate)
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / f"{key}{suffix}"
    if target.exists() and target.stat().st_size > 1024:
        return target, probe_duration(target), True

    temp = target.with_name(target.stem + ".part" + target.suffix)
    try:
        if engine == "voxcpm":
            _synth_voxcpm(text, rate, temp)
        else:
            _synth(text, voice, temp, rate)
    except TTSError:
        temp.unlink(missing_ok=True)
        raise
    except Exception as exc:
        temp.unlink(missing_ok=True)
        raise TTSError(f"TTS failed: {exc}") from exc
    if not temp.exists() or temp.stat().st_size < 1024:
        temp.unlink(missing_ok=True)
        raise TTSError("TTS produced an empty audio file")
    duration = probe_duration(temp)
    temp.replace(target)
    return target, duration, False