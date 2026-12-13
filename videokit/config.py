"""Runtime configuration from environment only; never persisted into job artifacts."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Narration speed. 1.3x is the house pace: denser scripts, less dead air per scene.
DEFAULT_TTS_RATE = 1.3


@dataclass
class Settings:
    search_backend: str = "auto"
    searxng_url: str | None = None
    searxng_key: str | None = None
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str = "gpt-4o-mini"
    tts_voice: str = "zh-CN-XiaoxiaoNeural"
    tts_rate: float = DEFAULT_TTS_RATE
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
        except ValueError:
            tts_rate = DEFAULT_TTS_RATE
        return cls(
            search_backend=os.environ.get("VIDEOKIT_SEARCH", "auto"),
            searxng_url=os.environ.get("SEARXNG_URL"),
            searxng_key=os.environ.get("SEARXNG_KEY"),
            llm_base_url=os.environ.get("VIDEOKIT_LLM_BASE_URL"),
            llm_api_key=os.environ.get("VIDEOKIT_LLM_API_KEY"),
            llm_model=os.environ.get("VIDEOKIT_LLM_MODEL", "gpt-4o-mini"),
            tts_voice=os.environ.get("VIDEOKIT_VOICE", "zh-CN-XiaoxiaoNeural"),
            tts_rate=tts_rate,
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
            "tts_voice": self.tts_voice,
            "tts_rate": self.tts_rate,
            "offline": self.offline,
        }
