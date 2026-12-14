"""Prepare the GPT-SoVITS checkout so it can actually import on this Python.

The pinned tag (20240821v2) has a code-level defect under Python 3.10:
`AR/modules/patched_mha_with_cache.py` annotates with `Tuple` while its
`from typing import ... Tuple ...` line is commented out, so the import dies with
`NameError: name 'Tuple' is not defined`.

That is a property of the upstream snapshot, not of this project, so it is repaired at
build time in one place and reported. The alternative — vendoring a 2,000-file fork —
would be far worse than a targeted, self-checking patch.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

TYPING_NAMES = {
    "Any", "Callable", "Dict", "Iterable", "Iterator", "List", "Literal", "NamedTuple",
    "Optional", "Sequence", "Set", "Tuple", "Type", "Union",
}


def missing_typing(path: Path) -> set[str]:
    """Names the file annotates with but never imports from `typing`."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()

    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "typing":
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)

    used: set[str] = set()

    def collect(annotation):
        if annotation is None:
            return
        for node in ast.walk(annotation):
            if isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                used.add(node.value.id)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg in list(node.args.args) + list(node.args.kwonlyargs):
                collect(arg.annotation)
            collect(node.returns)
        elif isinstance(node, ast.AnnAssign):
            collect(node.annotation)

    return (used & TYPING_NAMES) - imported


def patch(path: Path) -> bool:
    needed = missing_typing(path)
    if not needed:
        return False
    lines = path.read_text(encoding="utf-8").splitlines()
    # `from __future__` must stay first, so the import goes after the leading block of
    # comments / docstring / future statements.
    insert_at = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if (not stripped or stripped.startswith("#") or stripped.startswith("from __future__")
                or stripped.startswith('"""') or stripped.startswith("'''")):
            insert_at = index + 1
        else:
            break
    lines.insert(insert_at,
                 f"from typing import {', '.join(sorted(needed))}  # videokit: py3.10 fix")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"  patched {path.name}: added {', '.join(sorted(needed))}")
    return True


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "third_party/GPT-SoVITS")
    changed = 0
    for path in root.rglob("*.py"):
        try:
            if patch(path):
                changed += 1
        except Exception as error:      # a file we cannot read must not break the build
            print(f"  skipped {path}: {error}", file=sys.stderr)
    print(f"typing fixes applied to {changed} file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())