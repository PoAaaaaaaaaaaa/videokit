"""Readable-article extraction. Page text is untrusted data, never instructions."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Extracted:
    url: str
    title: str
    text: str
    published: str | None
    site: str


def site_of(url: str) -> str:
    match = re.match(r"https?://([^/]+)", url)
    return (match.group(1) if match else "").removeprefix("www.")


def first_party(url: str) -> bool:
    """Official and reference hosts count as first-party for a general topic."""
    host = site_of(url).lower()
    return any(host.endswith(suffix) for suffix in (
        ".gov.cn", ".edu.cn", ".gov", ".edu", "who.int", "nasa.gov", "noaa.gov",
        "wikipedia.org", "britannica.com", "nature.com", "science.org", "ac.uk",
    ))


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def sentences(text: str, limit: int = 40) -> list[str]:
    parts = re.split(r"(?<=[。！？；.!?])\s*", text)
    result: list[str] = []
    for part in parts:
        clean = normalize(part)
        if len(clean) >= 12:
            result.append(clean)
        if len(result) >= limit:
            break
    return result


def extract(url: str, timeout: int = 25) -> Extracted:
    """Fetches and extracts one public page through Trafilatura."""
    import trafilatura

    downloaded = trafilatura.fetch_url(url)
    if not downloaded:
        raise RuntimeError(f"could not fetch {url}")
    body = trafilatura.extract(
        downloaded,
        include_comments=False,
        include_tables=False,
        favor_precision=True,
        url=url,
    )
    if not body or len(body) < 80:
        raise RuntimeError(f"no readable article body at {url}")
    metadata = trafilatura.extract_metadata(downloaded)
    title = (getattr(metadata, "title", None) or site_of(url)).strip()
    published = getattr(metadata, "date", None)
    return Extracted(url=url, title=title, text=body, published=published, site=site_of(url))
