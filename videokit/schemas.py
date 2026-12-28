"""Validated data contracts shared by the CLI, pipeline and renderer."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Aspect = Literal["9x16", "16x9"]

# Six compositions on one grid. The names say what the frame is *for*, because a
# layout is chosen from the content, not from a catalogue of looks.
#
# Legacy names remain valid: an existing board or a habit still works, and each old
# name resolves to the composition that does the same job (see render/layouts.py).
ContentLayout = Literal["statement", "contrast", "list", "quote",
                        "magazine", "card", "immersive", "split", "kinetic",
                        "echo", "banner", "chapter", "press", "glow"]
Layout = Literal["canvas", "cover", "closing", "statement", "contrast", "list", "quote", "stat",
                 "photo_full", "photo_split", "photo_plate",
                 "hook", "summary", "magazine", "card", "immersive", "split", "kinetic",
                 "echo", "banner", "chapter", "press", "glow"]

MIN_DURATION = 180
MAX_DURATION = 600
MIN_SCENES = 18
MAX_SCENES = 40


def geometry(aspect: str, preview: bool) -> tuple[int, int]:
    """Returns the pixel size for one aspect; preview halves both dimensions."""
    base = (1080, 1920) if aspect == "9x16" else (1920, 1080)
    return (base[0] // 2, base[1] // 2) if preview else base


class Brief(BaseModel):
    topic: str = Field(min_length=2, max_length=200)
    template: str = "explain-v1"
    duration: int = Field(default=MIN_DURATION, ge=MIN_DURATION, le=MAX_DURATION)
    preview: bool = False
    aspects: list[Aspect] = Field(default_factory=lambda: ["9x16", "16x9"])
    language: Literal["zh"] = "zh"
    fixture: str | None = None
    prepared: str | None = None

    @field_validator("topic")
    @classmethod
    def _topic(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("topic must not be blank")
        return cleaned


class EvidenceItem(BaseModel):
    id: str
    title: str
    url: str
    site: str
    published: str | None = None
    fetched_at: str
    quote: str = Field(min_length=10)
    first_party: bool = False


class Evidence(BaseModel):
    items: list[EvidenceItem]

    @field_validator("items")
    @classmethod
    def _unique(cls, items: list[EvidenceItem]) -> list[EvidenceItem]:
        seen: set[str] = set()
        for item in items:
            if item.id in seen:
                raise ValueError(f"duplicate evidence id: {item.id}")
            seen.add(item.id)
        return items


PHOTO_MOTIONS = ("zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "still")


class Visual(BaseModel):
    kind: Literal["builtin_diagram", "photo"] = "builtin_diagram"
    key: str = "card"
    labels: list[str] = Field(default_factory=list)
    query: str | None = None
    license: str | None = None
    clean: bool = False
    # Photographic plate: a repo-relative image file the assistant chose on the web,
    # where it came from, the subject point the crop must keep, and how it moves.
    file: str | None = None
    url: str | None = None
    source: str | None = None
    credit: str | None = None
    label: str | None = None
    focus: list[float] | None = None
    motion: str | None = None


class Artwork(BaseModel):
    bg: str | list[str] = '#101418'
    layers: list[dict] | None = None
    poster: float | None = None


class Scene(Artwork):
    id: str = Field(pattern=r"^s\d{2}$")
    layout: Layout = "card"
    voiceover: str = Field(min_length=4, max_length=120)
    on_screen: str = Field(min_length=2, max_length=40)
    visual: Visual = Field(default_factory=Visual)
    evidence_ids: list[str] = Field(default_factory=list)
    # Short highlighted words shown by kinetic/immersive layouts, in speaking order.
    keywords: list[str] = Field(default_factory=list)
    # How this scene enters the cut: cut, dissolve, push_left, push_up.
    transition: str = "cut"


class Storyboard(BaseModel):
    title: str
    scenes: list[Scene] = Field(min_length=3, max_length=90)
    sources_line: str = ""

    @field_validator("scenes")
    @classmethod
    def _ids(cls, scenes: list[Scene]) -> list[Scene]:
        ids = [scene.id for scene in scenes]
        if len(set(ids)) != len(ids):
            raise ValueError("scene ids must be unique")
        return scenes


class Asset(BaseModel):
    scene_id: str
    kind: Literal["image", "audio", "diagram"]
    path: str
    source: str = "builtin"
    author: str | None = None
    license: str | None = None
    credit: str | None = None


class Assets(BaseModel):
    items: list[Asset] = Field(default_factory=list)


class Caption(BaseModel):
    start: float
    end: float
    text: str


class TimelineScene(Artwork):
    id: str
    layout: Layout
    start: float
    end: float
    audio: str
    background: str
    captions: list[Caption]
    evidence_ids: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    # Resolved from the storyboard so the renderer never needs the board itself.
    on_screen: str = ""
    # Photographic plate resolved for this scene; empty for typographic scenes.
    photo: str = ""
    photo_clean: bool = False
    photo_label: str = ""
    photo_credit: str = ""
    photo_focus: list[float] = Field(default_factory=lambda: [0.5, 0.45])
    photo_motion: str = "zoom_in"
    # How this scene enters: cut (default), dissolve, push_left, push_up or wipe.
    transition: str = "cut"


class Timeline(BaseModel):
    template: str = "explain-v1"
    template_version: str = "2.0.0"
    aspect: str = "9x16"
    width: int = 1080
    height: int = 1920
    duration: float
    voice: str
    scenes: list[TimelineScene]
    aspects: list[str] = Field(default_factory=lambda: ["9x16", "16x9"])
    captions_srt: str = "captions.srt"

    def variant(self, aspect: str, preview: bool) -> "Timeline":
        """Reuses the exact scene timing and captions under a different aspect."""
        width, height = geometry(aspect, preview)
        return self.model_copy(update={"aspect": aspect, "width": width, "height": height})


class VerifyReport(BaseModel):
    width: int
    height: int
    duration: float
    has_audio: bool
    has_video: bool
    captions_checked: int
    captions_visible: int
    size_bytes: int
    ok: bool
    problems: list[str] = Field(default_factory=list)


class JobResult(BaseModel):
    job_id: str
    topic: str = ""
    status: Literal["ok", "needs_review", "failed"]
    video: str | None = None
    videos: dict[str, str] = Field(default_factory=dict)
    sources: str | None = None
    template: str = "explain-v1"
    duration: float | None = None
    missing: list[str] = Field(default_factory=list)
    evidence: int = 0
    scenes: int = 0
    timings: dict[str, float] = Field(default_factory=dict)
    verify: VerifyReport | None = None
    error: str | None = None
