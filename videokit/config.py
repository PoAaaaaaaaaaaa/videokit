"""Runtime configuration from environment only; never persisted into job artifacts.

Two knobs decide how the video sounds, and both are read here so the same render
behaves identically in CI and on a phone:

* **voice** — which engine and which speaker. `edge` is the free, keyless default;
  `fish` speaks through Fish Audio's hosted Fish Speech models, which take a
  reference clip for the timbre. The engine name is part of the audio cache key,
  so switching never reuses a clip recorded by the other engine.
* **pronunciations** — explicit written→spoken pairs. This is how a series pins a
  name that the default table does not know, without touching code.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

# Narration speed. 1.3x is the house pace: denser scripts, less dead air per scene.
DEFAULT_TTS_RATE = 1.3
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
# Fish Speech voices are identified by a reference id, not by a locale name.
DEFAULT_FISH_MODEL = "s1"


@dataclass
class Settings:
    search_backend: str = "auto"
    searxng_url: str | None = None
    searxng_key: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    tts_engine: str = "edge"
    tts_voice: str = DEFAULT_VOICE
    tts_rate: float = DEFAULT_TTS_RATE
    fish_api_key: str | None = None
    fish_model: str = DEFAULT_FISH_MODEL
    fish_reference: str | None = None
    fish_reference_audio: str | None = None
    pronunciations: dict[str, str] = field(default_factory=dict)
    fonts: list[str] = field(default_factory=list)
    offline: bool = False
    cache_dir: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        fonts = [p for p in os.environ.get("VIDEOKIT_FONTS", "").split(os.pathsep) if p]
        cache = os.environ.get("VIDEOKIT_CACHE")
        rate = os.environ.get("VIDEOKIT_RATE", "").strip()
        try:
            tts_rate = float(rate) if rate else DEFAULT_TTS_RATE
            if not 0.7 <= tts_rate <= 2.0:
                tts_rate = DEFAULT_TTS_RATE
        except ValueError:
            tts_rate = DEFAULT_TTS_RATE
        engine = (os.environ.get("VIDEOKIT_TTS_ENGINE") or "edge").strip().lower()
        if engine == "gpt_sovits":
            engine = "voxcpm"
        if os.environ.get("FISH_API_KEY") and not os.environ.get("VIDEOKIT_TTS_ENGINE"):
            engine = "fish"
        return cls(
            search_backend=os.environ.get("VIDEOKIT_SEARCH", "auto"),
            searxng_url=os.environ.get("SEARXNG_URL"),
            searxng_key=os.environ.get("SEARXNG_KEY"),
            llm_base_url=os.environ.get("VIDEOKIT_LLM_BASE_URL"),
            llm_api_key=os.environ.get("VIDEOKIT_LLM_API_KEY"),
            llm_model=os.environ.get("VIDEOKIT_LLM_MODEL", "gpt-4o-mini"),
            tts_engine=engine,
            tts_voice=os.environ.get("VIDEOKIT_VOICE") or DEFAULT_VOICE,
            tts_rate=tts_rate,
            fish_api_key=os.environ.get("FISH_API_KEY"),
            fish_model=os.environ.get("VIDEOKIT_FISH_MODEL", DEFAULT_FISH_MODEL),
            fish_reference=os.environ.get("VIDEOKIT_FISH_REFERENCE") or None,
            fish_reference_audio=os.environ.get("VIDEOKIT_FISH_REFERENCE_AUDIO") or None,
            pronunciations=_pronunciations(),
            fonts=fonts,
            offline=os.environ.get("VIDEOKIT_OFFLINE", "0") == "1",
            cache_dir=str(Path(cache).expanduser()) if cache else None,
        )

    def redacted(self) -> dict[str, object]:
        """Reports which capabilities are configured without echoing any secret."""
        return {
            "search_backend": self.search_backend,
            "search_configured": bool(self.searxng_url),
            "llm_configured": bool(self.llm_base_url and self.llm_api_key),
            "tts_engine": self.tts_engine,
            "tts_voice": self.tts_voice,
            "tts_rate": self.tts_rate,
            "fish_configured": bool(self.fish_api_key),
            "fish_voice_cloned": bool(self.fish_reference or self.fish_reference_audio),
            "pronunciation_rules": len(self.pronunciations),
            "offline": self.offline,
        }


def _pronunciations() -> dict[str, str]:
    """Written→spoken pairs from an inline JSON map or a file path.

    A series with its own vocabulary points VIDEOKIT_PRONUNCIATIONS at a JSON file
    in the repository, so the mapping is versioned with the script that needs it.
    """
    raw = os.environ.get("VIDEOKIT_PRONUNCIATIONS", "").strip()
    if not raw:
        return {}
    payload: object
    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
        except ValueError:
            return {}
    else:
        path = Path(raw)
        if not path.is_file():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return {}
    if not isinstance(payload, dict):
        return {}
    table: dict[str, str] = {}
    for key, value in payload.items():
        written, spoken = str(key).strip(), str(value).strip()
        if written and spoken:
            table[written] = spoken
    return table