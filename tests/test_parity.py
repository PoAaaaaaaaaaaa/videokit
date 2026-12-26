"""The phone-side preview and the build-side synthesis must agree.

They are separate implementations on purpose: the pipeline ships to GitHub Actions
where the package is installed, and the preview runs on a phone where it is not. If
they drift, the preview stops predicting the audio, which is worse than having no
preview at all — so parity is a test, not a convention.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from videokit.pronounce import pronounce  # noqa: E402

HELPER = Path(__file__).resolve().parents[1] / "assets" / "gh_secret.py"

CASES = [
    "AMD 的锐龙处理器在重庆的工厂里量产，参数很重要。",
    "模型结构上的改进让同样的参数量用更少乘加完成推理。",
    "RTX 4090 和 RX 7900 的对比",
    "NVIDIA 与 TSMC 合作，行业增长很快。",
    "给 GPU 和 CPU 都加上了 CUDA 支持。",
    "这是 Award 奖杯。",
    "重庆的银行行长谈行业增长",
    "整数是 3 纳米，不是三纳米。",
    "LLM 和 API 都用 JSON 传递。",
    "重启之后 Growth 这个词不该变化",
]


@pytest.mark.skipif(not HELPER.is_file(), reason="helper is not present")
@pytest.mark.parametrize("text", CASES)
def test_preview_matches_pipeline(text: str):
    reading = pronounce(text)
    result = subprocess.run([sys.executable, str(HELPER), "pronounce", text],
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-300:]
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["written"] == reading.written, "written text diverged"
    assert payload["spoken"] == reading.spoken, (
        f"spoken text diverged for {text!r}:\n"
        f"  pipeline: {reading.spoken}\n"
        f"  preview : {payload['spoken']}"
    )


@pytest.mark.skipif(not HELPER.is_file(), reason="helper is not present")
def test_helper_runs_without_the_pipeline_package():
    """The phone has no `videokit` module, so the helper must not need one."""
    result = subprocess.run([sys.executable, str(HELPER), "pronounce", "测试 AMD"],
                            capture_output=True, text=True, timeout=60,
                            cwd="/")            # a working directory with no package
    assert result.returncode == 0
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert "error" not in payload
    assert "A M D" in payload["spoken"]