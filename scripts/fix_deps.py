"""Repair the LangSegment 0.2.0 packaging defect with a minimal, surgical edit.

The only version on PyPI defines `setfilters` / `getfilters` but its `__init__.py`
imports `setLangfilters` / `getLangfilters`, which do not exist — so the package cannot
be imported at all. GPT-SoVITS only calls `setfilters` / `getTexts`.

The import line is rewritten to exactly what the module provides; every other line in
`__init__.py` (notably `__version__`) is preserved, because rewriter bugs of the
"rebuilt the whole file and lost a line" kind are exactly what this is meant to avoid.
"""
from __future__ import annotations

import sys
from pathlib import Path

DEFINED = ("LangSegment", "setfilters", "getfilters", "getTexts", "getCounts",
           "classify", "printList")


def locate() -> Path | None:
    """Finds site-packages/LangSegment without importing it (the import is what breaks)."""
    import importlib.util
    spec = importlib.util.find_spec("LangSegment")
    if spec and spec.submodule_search_locations:
        return Path(list(spec.submodule_search_locations)[0])
    for entry in sys.path:
        if not entry:
            continue
        candidate = Path(entry) / "LangSegment"
        if (candidate / "__init__.py").is_file():
            return candidate
    return None


def repair_langsegment() -> int:
    package = locate()
    if package is None:
        print("  LangSegment not installed", file=sys.stderr)
        return 0
    module = package / "LangSegment.py"
    init = package / "__init__.py"
    if not module.is_file() or not init.is_file():
        print(f"  unexpected layout under {package}", file=sys.stderr)
        return 0

    source = module.read_text(encoding="utf-8")
    defined = [name for name in DEFINED
               if f"def {name}" in source or f"class {name}" in source]
    if not defined:
        print("  could not determine module exports", file=sys.stderr)
        return 0

    lines = init.read_text(encoding="utf-8").splitlines()
    rebuilt: list[str] = []
    changed = 0
    for line in lines:
        if line.startswith("from .LangSegment import"):
            wanted = f"from .LangSegment import {','.join(defined)}"
            if line.strip() != wanted:
                rebuilt.append(wanted)
                changed += 1
                continue
        rebuilt.append(line)
    if not changed:
        print("  LangSegment/__init__.py already correct")
        return 0
    init.write_text("\n".join(rebuilt) + "\n", encoding="utf-8")
    print(f"  repaired __init__.py: imports {','.join(defined)}")
    return 1


def main() -> int:
    changed = repair_langsegment()
    print(f"dependency repairs applied: {changed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())