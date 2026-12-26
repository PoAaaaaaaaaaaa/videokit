#!/usr/bin/env python3
"""Prepares a pool of local VoxCPM 1.5 servers for AI voice cloning.

Downloads the prebuilt CPU binary and Q8_0 GGUF weights from the repository's own
fixed Release (`voxcpm-runtime-v1`), verifies SHA-256, starts N background servers
(each with its own thread slice), and registers the narrator reference clip once
per server so per-line synthesis only sends text.

Usage:
  python3 scripts/voxcpm_setup.py start   # idempotent; writes .voxcpm/ports.json
  python3 scripts/voxcpm_setup.py stop
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

TAG = "voxcpm-runtime-v1"
MODEL_NAME = "voxcpm1.5-q8_0-audiovae-f16.gguf"
BIN_NAME = "voxcpm-server"
MODEL_SHA256 = "bbc76d84b9cb429968d092518152813d2a354219d4c5e98592d2df420691128d"
BIN_SHA256 = "19abe2132ab109e0b22780b3326f4dea47a4243dd110505859d7ff1a28c628db"
BASE_PORTS = [18881, 18882, 18883, 18884, 18885, 18886]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def repo_url(rel_path: str, asset: str) -> str:
    return f"https://github.com/{rel_path}/releases/download/{TAG}/{asset}"


def download(url: str, dest: Path, expected_size: int = 0) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and (expected_size <= 0 or dest.stat().st_size == expected_size):
        return
    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=600) as r, tmp.open("wb") as out:
                shutil.copyfileobj(r, out, length=1 << 20)
            if expected_size and tmp.stat().st_size != expected_size:
                raise RuntimeError(f"size mismatch {tmp.stat().st_size} != {expected_size}")
            tmp.replace(dest)
            return
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            print(f"[voxcpm] download retry {attempt + 1}: {exc}", flush=True)
            time.sleep(2 + attempt * 2)
    raise RuntimeError(f"download failed: {url}")


def http_json(url: str, payload: dict | None = None, timeout: float = 300):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return json.loads(body) if body else {}


def multipart_register(port: int, voice_id: str, text: str, audio: bytes) -> dict:
    boundary = f"----vkb{int(time.time() * 1000)}"
    body = b""
    for name, val in [("id", voice_id), ("text", text)]:
        body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8")
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"ref.wav\"\r\n"
             f"Content-Type: audio/wav\r\n\r\n").encode("utf-8") + audio + b"\r\n"
    body += f"--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/voices", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


def default_ref_text(root: Path) -> str:
    env_text = os.environ.get("VIDEOKIT_VOXCPM_REF_TEXT", "").strip()
    if env_text:
        return env_text
    sidecar = root / "assets" / "voice" / "ref.txt"
    if sidecar.is_file():
        return sidecar.read_text(encoding="utf-8").strip()
    return "我刚才发来了短信他让我买这个防盗警报器和玄关辅助锁和外面的感应灯"


def stop(root: Path) -> None:
    work = root / ".voxcpm"
    for pid_file in work.glob("server-*.pid") if work.exists() else []:
        try:
            pid = int(pid_file.read_text().strip())
            os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
        pid_file.unlink(missing_ok=True)


def start(root: Path) -> None:
    work = root / ".voxcpm"
    work.mkdir(parents=True, exist_ok=True)
    if (work / "ports.json").is_file():
        info = json.loads((work / "ports.json").read_text())
        alive = 0
        for port in info.get("ports", []):
            try:
                http_json(f"http://127.0.0.1:{port}/v1/voices/narrator", timeout=5)
                alive += 1
            except Exception:
                pass
        if alive and alive == len(info["ports"]):
            print(f"[voxcpm] reusing {alive} ready servers", flush=True)
            return

    rel_repo = os.environ.get("GITHUB_REPOSITORY", "")
    tag = os.environ.get("VIDEOKIT_VOXCPM_TAG", TAG)

    def url_of(asset: str) -> str:
        return f"https://github.com/{rel_repo}/releases/download/{tag}/{asset}" if rel_repo else repo_url("", asset)

    bin_path = work / BIN_NAME
    model_path = work / MODEL_NAME
    print("[voxcpm] fetching runtime binary and weights...", flush=True)
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(download, url_of(BIN_NAME), bin_path, 0)
        f2 = ex.submit(download, url_of(MODEL_NAME), model_path, 0)
        f1.result(); f2.result()
    bin_path.chmod(0o755)
    if tag == TAG:
        if sha256_file(model_path) != MODEL_SHA256:
            model_path.unlink(missing_ok=True)
            raise RuntimeError("VoxCPM 模型权重 SHA-256 校验失败，已删除坏文件")
        if sha256_file(bin_path) != BIN_SHA256:
            bin_path.unlink(missing_ok=True)
            raise RuntimeError("VoxCPM 运行时二进制 SHA-256 校验失败，已删除坏文件")

    # Confirm the binary runs (Ubuntu 26.04 uses glibc newer than build; static-ish ggml links libc/libm/libstdc++).
    chk = subprocess.run([str(bin_path), "--help"], capture_output=True, text=True, timeout=30)
    if chk.returncode != 0:
        raise RuntimeError(f"voxcpm-server binary cannot start: {chk.stderr[-400:]}")

    cpu_count = os.cpu_count() or 4
    requested_workers = int(os.environ.get("VIDEOKIT_TTS_WORKERS") or min(2, max(1, cpu_count // 2)))
    workers = max(1, min(requested_workers, BASE_PORTS.__len__()))
    threads_per_server = max(1, cpu_count // workers)
    timesteps = int(os.environ.get("VIDEOKIT_VOXCPM_STEPS") or "8")
    ref_clip = Path(os.environ.get("VIDEOKIT_VOXCPM_REF") or root / "assets" / "voice" / "ref.wav")
    if not ref_clip.is_file():
        raise RuntimeError(f"reference clip missing: {ref_clip}")
    ref_text = default_ref_text(root)

    stop(root)
    ports = BASE_PORTS[:workers]
    procs = []
    for port in ports:
        voice_dir = work / f"voices-{port}"
        voice_dir.mkdir(exist_ok=True)
        log_path = work / f"server-{port}.log"
        log = open(log_path, "wb")
        cmd = [
            str(bin_path), "--model-path", str(model_path), "--model-name", "voxcpm-1.5",
            "--voice-dir", str(voice_dir), "--port", str(port), "--threads", str(threads_per_server),
            "--inference-timesteps", str(timesteps), "--host", "127.0.0.1", "--disable-auth",
            "--max-queue", "16",
        ]
        p = subprocess.Popen(cmd, cwd=root, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        (work / f"server-{port}.pid").write_text(str(p.pid))
        procs.append((port, p.pid, log_path))
        print(f"[voxcpm] started server pid={p.pid} port={port} threads={threads_per_server}", flush=True)

    for port in ports:
        deadline = time.time() + 180
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(1)
        else:
            tail = (work / f"server-{port}.log").read_text(errors="replace")[-1500:]
            raise RuntimeError(f"voxcpm server {port} not healthy: {tail}")

    audio_bytes = ref_clip.read_bytes()

    def reg(port):
        try:
            multipart_register(port, "narrator", ref_text, audio_bytes)
            return (port, "registered")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 409 and "voice_exists" in body:
                return (port, "already-registered")
            raise

    with cf.ThreadPoolExecutor(max_workers=len(ports)) as ex:
        for result in ex.map(reg, ports):
            print(f"[voxcpm] voice {result[1]} on port {result[0]}", flush=True)

    (work / "ports.json").write_text(json.dumps({"ports": ports, "model": "voxcpm1.5-q8_0", "timesteps": timesteps}))
    # Smoke test one short phrase on server 1 to verify audio is non-empty.
    t0 = time.time()
    req = urllib.request.Request(
        f"http://127.0.0.1:{ports[0]}/v1/audio/speech",
        data=json.dumps({"model": "voxcpm-1.5", "input": "音色加载完成。", "voice": "narrator", "response_format": "wav", "speed": 1.0}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
    if len(body) < 2000:
        raise RuntimeError("VoxCPM smoke test returned empty audio")
    print(f"[voxcpm] ready ({len(ports)} workers), smoke audio {len(body)} bytes in {time.time() - t0:.1f}s", flush=True)


def main() -> None:
    root = Path(os.environ.get("VIDEOKIT_VOXCPM_ROOT") or os.getcwd())
    action = sys.argv[1] if len(sys.argv) > 1 else "start"
    if action == "stop":
        stop(root)
    else:
        start(root)


if __name__ == "__main__":
    main()
