"""Evidence collection: search → extract → quote → dedupe → snapshot."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .providers import extract as extract_mod
from .providers import search as search_mod
from .schemas import Evidence, EvidenceItem


MIN_QUOTE = 18
MAX_QUOTE = 260


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def job_id_for(topic: str) -> str:
    """Stable, filesystem-safe id: same topic lands on the same snapshot."""
    digest = hashlib.sha1(topic.encode("utf-8")).hexdigest()[:10]
    return f"vk-{datetime.now(timezone.utc):%Y%m%d}-{digest}"


@dataclass
class EvidenceOutcome:
    evidence: Evidence
    missing: list[str]
    conflicts: list[str]
    queries: list[str]


def _pick_quote(text: str) -> str | None:
    """Chooses one self-contained sentence; rejects table noise and stubs."""
    for sentence in extract_mod.sentences(text):
        if len(sentence) < MIN_QUOTE:
            continue
        if sentence.count("|") > 2 or sentence.count("\t") > 0:
            continue
        return sentence[:MAX_QUOTE]
    return None


def _queries(topic: str) -> list[str]:
    """Topic plus one narrowed variant; no unbounded query fan-out."""
    base = topic.strip().rstrip("？?。.")
    return [base, f"{base} 原理 原因"]


def collect(topic: str, settings, work_dir: Path, limit: int = 4) -> EvidenceOutcome:
    """Collects independent evidence items and persists raw text for offline re-render."""
    missing: list[str] = []
    items: list[EvidenceItem] = []
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    queries = _queries(topic)
    raw_dir = work_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    if settings.offline:
        return EvidenceOutcome(Evidence(items=[]), ["offline mode: no live evidence collection"], [], queries)

    for query in queries:
        if len(items) >= limit:
            break
        try:
            candidates = search_mod.search(query, settings.search_backend, settings.searxng_url,
                                           settings.searxng_key, limit=8)
        except search_mod.SearchError as exc:
            missing.append(str(exc))
            break
        ranked = sorted(candidates, key=lambda c: (not extract_mod.first_party(c.url), c.rank))
        for candidate in ranked:
            if len(items) >= limit:
                break
            if candidate.url in seen_urls:
                continue
            seen_urls.add(candidate.url)
            try:
                page = extract_mod.extract(candidate.url)
            except Exception:
                continue
            quote = _pick_quote(page.text)
            if quote is None:
                continue
            fingerprint = hashlib.sha1(quote.encode()).hexdigest()[:16]
            if fingerprint in seen_hashes:
                continue
            seen_hashes.add(fingerprint)
            item_id = f"ev_{len(items) + 1:02d}"
            items.append(EvidenceItem(
                id=item_id,
                title=page.title[:120],
                url=page.url,
                site=page.site,
                published=page.published,
                fetched_at=now_iso(),
                quote=quote,
                first_party=extract_mod.first_party(page.url),
            ))
            (raw_dir / f"{item_id}.txt").write_text(
                f"{page.title}\n{page.url}\n\n{page.text}", encoding="utf-8")

    if not items:
        missing.append("no readable first-party page yielded a usable quote")
    return EvidenceOutcome(Evidence(items=items), missing, [], queries)


def load(work_dir: Path) -> Evidence:
    return Evidence.model_validate_json((work_dir / "evidence.json").read_text(encoding="utf-8"))


def snapshot_urls(evidence: Evidence) -> list[str]:
    return [item.url for item in evidence.items]
