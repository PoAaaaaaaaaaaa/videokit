"""Terminology: a name must keep its spelling, and a rewrite is a hard error.

The reported symptom was a caption that read differently from the voice. One cause
is a translated name: the script says 超微半导体, the narrator is asked to read that,
and the viewer expecting "AMD" hears something else. These tests pin the behaviour
so it cannot come back: the substitution table, the lock, the audit, and the fact
that an unknown name is left alone rather than guessed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from videokit import terms  # noqa: E402


def test_latin_terms_are_locked_with_model_numbers():
    locked = terms.LockedTerms()
    locked.lock_text("RTX 4090 和 RX 7900 都是显卡，TSMC 代工。")
    assert "RTX 4090" in locked.terms
    assert "RX 7900" in locked.terms
    assert "TSMC" in locked.terms


def test_chinese_renderings_are_detected_even_in_full_width():
    locked = terms.LockedTerms()
    locked.lock_text("AMD 的锐龙很省电。")
    # Full-width letters are the same name to a reader, and must be to the check.
    assert locked.rewritten("超微半导体的锐龙很省电。")
    assert locked.rewritten("ＡＭＤ的锐龙很省电。") == []


def test_audit_reports_a_translated_name_by_scene():
    rows = [
        {"voiceover": "超微半导体的显卡卖得好。", "on_screen": "超微半导体卖得好", "keywords": ["显卡"]},
        {"voiceover": "AMD 的架构更省电。", "on_screen": "AMD 架构", "keywords": ["架构"]},
    ]
    _locked, problems = terms.audit_board(rows)
    assert any("第 1 幕" in item for item in problems)
    assert all("第 2 幕" not in item for item in problems)


def test_a_spoken_name_suggests_but_does_not_block_on_screen():
    """Subtitles already show the spoken term verbatim; forcing it into the headline reads badly."""
    rows = [{"voiceover": "NVIDIA 的做法不同。", "on_screen": "厂商的做法不同",
             "keywords": ["策略"]}]
    _locked, problems = terms.audit_board(rows)
    assert problems == []
    assert any("NVIDIA" in item for item in terms.latin_headline_hints(rows))


def test_a_name_on_screen_satisfies_the_rule():
    rows = [{"voiceover": "NVIDIA 的做法不同。", "on_screen": "NVIDIA 的做法",
             "keywords": ["策略"]}]
    _locked, problems = terms.audit_board(rows)
    assert problems == []


def test_glossary_terms_are_not_required_when_the_scene_does_not_speak_them():
    """A board that mentions AMD in one scene must not be forced to repeat it everywhere."""
    rows = [
        {"voiceover": "AMD 的锐龙很省电。", "on_screen": "AMD 锐龙", "keywords": ["省电"]},
        {"voiceover": "另一件事是散热。", "on_screen": "散热", "keywords": ["散热"]},
    ]
    _locked, problems = terms.audit_board(rows)
    assert problems == []


@pytest.mark.parametrize("text", [
    "超微半导体的显卡卖得好。",
    "英伟达在同一时期压价。",
    "台积电的产能分配决定出货。",
])
def test_common_translations_are_rejected(text: str):
    locked = terms.LockedTerms()
    locked.lock_text("AMD NVIDIA TSMC 都是公司。")
    assert locked.rewritten(text)


def test_unknown_name_is_left_alone():
    locked = terms.LockedTerms()
    locked.lock_text("This mentions AcmeCorp once.")
    assert "AcmeCorp" in locked.terms
    assert locked.rewritten("This mentions AcmeCorp once.") == []


def test_prepared_load_rejects_a_translated_name(tmp_path: Path):
    """The pipeline refuses the board, not just warns about it."""
    from videokit import prepared

    payload = {
        "topic": "术语测试", "duration": 180,
        "evidence": [{"id": "ev_01", "url": "https://example.com/a",
                      "quote": "公开资料显示单位算力成本在一年内显著下降，具体幅度因口径不同而异。",
                      "title": "研究", "site": "example.com"}],
        "scenes": [],
    }
    filler = ("制程从五纳米走到三纳米，同一块晶圆能切出更多裸片，单位成本自然下降，这是最直接的一条。"
              "架构优化让同样的晶体管做更多的事，这部分收益往往被低估，因为参数表上看不出来。")
    payload["scenes"].append({"layout": "cover", "voiceover": "开场一句话说明主题即可。",
                              "on_screen": "开场", "keywords": ["主题"],
                              "evidence_ids": ["ev_01"]})
    payload["scenes"].append({"layout": "statement", "voiceover": "超微半导体的显卡卖得很好。",
                              "on_screen": "超微半导体", "keywords": ["显卡"],
                              "evidence_ids": ["ev_01"]})
    for _ in range(16):
        payload["scenes"].append({"layout": "statement", "voiceover": filler,
                                  "on_screen": "制程进步", "keywords": ["制程"],
                                  "evidence_ids": ["ev_01"]})
    payload["scenes"].append({"layout": "closing", "voiceover": "以上资料可以自行核对。",
                              "on_screen": "核对来源", "keywords": [], "evidence_ids": []})

    import json
    target = tmp_path / "job.json"
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(prepared.PreparedError) as caught:
        prepared.load(target)
    assert "AMD" in str(caught.value)