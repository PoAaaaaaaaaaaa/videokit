"""Search backend adapters. Returns candidate URLs only; never treats results as evidence."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from dataclasses import dataclass


@dataclass
class Candidate:
    url: str
    title: str = ""
    rank: int = 0


class SearchError(RuntimeError):
    pass


def _get_json(url: str, headers: dict[str, str], timeout: int = 25) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": "videokit/0.1 (+evidence)", **headers})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read().decode("utf-8", "replace")
    return json.loads(payload)


def searxng(query: str, base_url: str, api_key: str | None = None, limit: int = 8) -> list[Candidate]:
    """Queries a self-hosted SearXNG JSON endpoint."""
    params = urllib.parse.urlencode({"q": query, "format": "json", "language": "zh-CN"})
    url = f"{base_url.rstrip('/')}/search?{params}"
    headers = {"X-API-Key": api_key} if api_key else {}
    try:
        data = _get_json(url, headers)
    except Exception as exc:
        raise SearchError(f"SearXNG request failed: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise SearchError("SearXNG did not return a JSON result list; enable the JSON output format")
    candidates: list[Candidate] = []
    for index, item in enumerate(data["results"][:limit]):
        if not isinstance(item, dict):
            continue
        url_value = str(item.get("url") or "")
        if url_value.startswith("http"):
            candidates.append(Candidate(url=url_value, title=str(item.get("title") or ""), rank=index))
    return candidates


def wikipedia(query: str, limit: int = 6, language: str = "zh") -> list[Candidate]:
    """Uses the public MediaWiki search API; needs no key and returns article URLs."""
    params = urllib.parse.urlencode({
        "action": "query", "list": "search", "srsearch": query,
        "format": "json", "srlimit": str(limit), "utf8": "1",
    })
    url = f"https://{language}.wikipedia.org/w/api.php?{params}"
    try:
        data = _get_json(url, {}, timeout=20)
    except Exception as exc:
        raise SearchError(f"Wikipedia search failed: {exc}") from exc
    if not isinstance(data, dict):
        raise SearchError("Wikipedia returned an unexpected payload")
    hits = (data.get("query") or {}).get("search") if isinstance(data.get("query"), dict) else None
    if not isinstance(hits, list):
        raise SearchError("Wikipedia returned no result list")
    candidates: list[Candidate] = []
    for index, item in enumerate(hits[:limit]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        page = urllib.parse.quote(title.replace(" ", "_"))
        candidates.append(Candidate(url=f"https://{language}.wikipedia.org/wiki/{page}", title=title, rank=index))
    return candidates


def search(query: str, backend: str, base_url: str | None, api_key: str | None = None,
           limit: int = 8) -> list[Candidate]:
    """Dispatches to the configured backend; SearXNG is optional, Wikipedia is the zero-key default."""
    if backend == "searxng":
        if not base_url:
            return wikipedia(query, min(limit, 6))
        return searxng(query, base_url, api_key, limit)
    if backend == "wikipedia":
        return wikipedia(query, min(limit, 6))
    raise SearchError(f"unsupported search backend: {backend}")
