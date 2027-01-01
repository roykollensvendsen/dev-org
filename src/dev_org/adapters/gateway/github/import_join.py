"""Join a Python file whose only clash is new imports on both sides (issue #5450).

Two small deliveries often each add an import at the top of the same Python
file. Git then stops the conflict rebase on that file, although no judgement
is needed: the right answer keeps both sides' import lines, each once, in
sorted order. A conflict region holding any other line, or a joined file that
no longer compiles, is left alone so the rebase aborts as before.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable

    #: Runs one git command in a checkout folder.
    Git = Callable[..., subprocess.CompletedProcess[str]]

#: One whole-line import: ``import x`` or ``from x import y``, never a bracket left open.
_IMPORT = re.compile(r"^(?:import\s+[\w., ]+|from\s+[\w.]+\s+import\s+[\w., ]+)(?:\s+#.*)?$")


def _is_import(line: str) -> bool:
    """True for a top-level single-line import statement."""
    return bool(_IMPORT.match(line.rstrip()))


def _joined_region(ours: list[str], theirs: list[str]) -> list[str] | None:
    """Both sides' import lines once each, sorted; None when a side holds anything else."""
    lines = [line.rstrip("\n") for line in ours + theirs]
    kept = [line for line in lines if line.strip()]
    if not all(_is_import(line) for line in kept):
        return None
    return [f"{line.rstrip()}\n" for line in sorted(set(kept))]


def join_import_conflicts(text: str) -> str | None:
    """``text`` with every conflict region replaced by its joined imports; None when one cannot be.

    Reads git's markers, with or without the base section of the ``diff3``
    style; the base lines are dropped, since both sides only added imports.
    """
    out: list[str] = []
    sides: list[list[str]] = []
    regions = 0
    for line in text.splitlines(keepends=True):
        if line.startswith("<<<<<<< "):
            sides = [[]]
        elif not sides:
            out.append(line)
        elif line.startswith("||||||| ") or line.rstrip() == "=======":
            sides.append([])
        elif line.startswith(">>>>>>> "):
            joined = _joined_region(sides[0], sides[-1])
            if joined is None:
                return None
            out.extend(joined)
            sides, regions = [], regions + 1
        else:
            sides[-1].append(line)
    if sides or not regions:
        return None
    return "".join(out)


def _compiles(text: str, path: str) -> bool:
    """True when ``text`` is valid Python."""
    try:
        compile(text, path, "exec")
    except SyntaxError, ValueError:
        return False
    return True


def join_python_imports(git: Git, folder: str, paths: set[str]) -> set[str]:
    """Resolve each conflicted ``.py`` path whose clash is only imports; the paths resolved.

    A path stays unresolved, and so aborts the rebase, when a region holds a
    line other than an import or when the joined text does not compile.
    """
    resolved: set[str] = set()
    for path in sorted(p for p in paths if p.endswith(".py")):
        file = Path(folder) / path
        if not file.is_file():
            continue
        joined = join_import_conflicts(file.read_text(encoding="utf-8"))
        if joined is None or not _compiles(joined, path):
            continue
        file.write_text(joined, encoding="utf-8")
        git(folder, "add", "--", path)
        resolved.add(path)
    return resolved
