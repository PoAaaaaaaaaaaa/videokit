"""Publishes each render as a public GitHub Release and prints direct download links.

Artifacts need a login and expire; a release asset on a public repo can be fetched
with a plain GET, which is what "give me a link I can just download" means.
"""

from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TAG_PREFIX = "video"
API = "https://api.github.com"


class PublishError(RuntimeError):
    pass


def _request(url: str, token: str, method: str = "GET", body: bytes | None = None,
             content_type: str = "application/json", timeout: int = 90) -> tuple[int, dict]:
    request = urllib.request.Request(url, data=body, method=method, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "videokit",
        "Content-Type": content_type,
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
            return response.status, (json.loads(payload) if payload else {})
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")[:300]
        return error.code, {"message": detail}


def ensure_public(repo: str, token: str) -> bool:
    """Flips the repository to public so links work without a login."""
    status, payload = _request(f"{API}/repos/{repo}", token)
    if status != 200:
        raise PublishError(f"cannot read repository {repo}: HTTP {status}")
    if not payload.get("private", True):
        return False
    status, _payload = _request(f"{API}/repos/{repo}", token, method="PATCH",
                                body=json.dumps({"private": False}).encode())
    if status not in (200, 201):
        raise PublishError(f"cannot make {repo} public: HTTP {status}")
    return True


def upload_asset(repo: str, token: str, tag: str, title: str, files: list[Path],
                 notes: str = "") -> list[dict]:
    """Creates (or reuses) a release and uploads each file, returning browser URLs."""
    status, release = _request(f"{API}/repos/{repo}/releases", token, method="POST", body=json.dumps({
        "tag_name": tag, "name": title, "body": notes or title, "draft": False, "prerelease": False,
    }).encode())
    if status == 422:
        status, release = _request(f"{API}/repos/{repo}/releases/tags/{urllib.parse.quote(tag)}", token)
        if status != 200:
            raise PublishError(f"release {tag} exists but cannot be read: HTTP {status}")
    elif status not in (200, 201):
        raise PublishError(f"cannot create release {tag}: HTTP {status} {release.get('message', '')}")

    upload_url = str(release.get("upload_url") or "").split("{")[0]
    html_url = str(release.get("html_url") or f"https://github.com/{repo}/releases/tag/{tag}")
    if not upload_url:
        raise PublishError("release response has no upload_url")

    existing = {str(asset.get("name")): asset for asset in (release.get("assets") or [])}
    uploaded: list[dict] = []
    for path in files:
        name = path.name
        previous = existing.get(name)
        if previous is not None:
            # Re-running the same tag should replace the asset, not fail on conflict.
            _request(f"{API}/repos/{repo}/releases/assets/{previous.get('id')}", token, method="DELETE")
        data = path.read_bytes()
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        query = urllib.parse.urlencode({"name": name})
        status, asset = _request(f"{upload_url}?{query}", token, method="POST", body=data,
                                 content_type=mime, timeout=300)
        if status not in (200, 201):
            raise PublishError(f"upload {name} failed: HTTP {status} {asset.get('message', '')}")
        uploaded.append({
            "name": name,
            "size": len(data),
            "url": str(asset.get("browser_download_url") or
                       f"https://github.com/{repo}/releases/download/{tag}/{urllib.parse.quote(name)}"),
        })
    return uploaded


def job_slug(topic: str) -> str:
    """Short, stable tag suffix derived from the topic."""
    total = 0
    for char in topic:
        total = (total * 31 + ord(char)) % 1_000_000_007
    return f"{total:08x}"


def publish_outputs(work_dir: Path, topic: str, repo: str, token: str,
                    run_id: str | None = None) -> dict:
    """Makes the repo public, uploads both videos plus sources, returns direct links."""
    made_public = ensure_public(repo, token)
    videos = sorted(work_dir.glob("video_*.mp4"))
    if not videos:
        raise PublishError(f"no rendered video found in {work_dir}")
    extras = [path for path in (work_dir / "sources.md", work_dir / "captions.srt",
                                work_dir / "timeline.json") if path.exists()]
    # Covers ship with the video, so the uploader never has to make one by hand.
    cover_dir = work_dir / "covers"
    if cover_dir.is_dir():
        extras.extend(sorted(cover_dir.glob("*.png")))
    tag = f"{TAG_PREFIX}-{job_slug(topic)}-{run_id or os.environ.get('GITHUB_RUN_ID', 'local')}"
    assets = upload_asset(repo, token, tag, f"VideoKit · {topic[:60]}", videos + extras,
                          notes=f"主题：{topic}")
    return {
        "repo_public": True,
        "made_public_now": made_public,
        "release": f"https://github.com/{repo}/releases/tag/{tag}",
        "downloads": assets,
        "videos": {asset["name"]: asset["url"] for asset in assets if asset["name"].endswith(".mp4")},
        "covers": {asset["name"]: asset["url"] for asset in assets if asset["name"].endswith(".png")},
    }


def main() -> int:
    """CI entry point: publish ./outputs/<job> and print the result as JSON."""
    import argparse

    parser = argparse.ArgumentParser(prog="videokit.publish")
    parser.add_argument("job_dir")
    parser.add_argument("--topic", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-id", default=None)
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("VIDEOKIT_GITHUB_TOKEN")
    if not token:
        print(json.dumps({"ok": False, "error": "GITHUB_TOKEN is not available"}, ensure_ascii=False))
        return 2
    try:
        result = publish_outputs(Path(args.job_dir), args.topic, args.repo, token, args.run_id)
    except PublishError as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())