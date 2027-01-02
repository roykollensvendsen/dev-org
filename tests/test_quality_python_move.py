"""Moving the Python quality reader into its own folder changed nothing it measures (issue #4421).

The kept document was printed by ``dev-org quality --json`` on the small package
below with the reader still in its two loose files; the same command must print
the same document now. Only the parts that depend on the clock or on this
machine's trace are left out of the comparison.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from pathlib import Path
from typing import Any

from dev_org.entries.commands import quality as quality_cmd

KEPT = Path(__file__).resolve().parent / "fixtures" / "quality_python_move.json"
#: The fields that change with the time of the run or this machine's delivery trace.
UNSTABLE = ("measured_at", "deliveries", "delivery_effect")
#: The sections added to the document after the move, which the kept copy predates (issues #4205, #5856).
ADDED_SINCE = ("costly_edges", "module_edges", "unreached", "module_folders")

FILES = {
    "__init__.py": '"""A small package to measure."""\n',
    "foundation/state/__init__.py": '"""Keeps the numbers."""\n',
    "foundation/state/store.py": (
        '"""Stores numbers."""\n\nTOTAL = 0\n\n\n'
        "def add(n: int, *, loud: bool = False) -> int:\n"
        '    """Add n."""\n    global TOTAL\n    TOTAL += n\n'
        "    if loud and n > 1:\n        print(n)\n    return TOTAL\n"
    ),
    "core/__init__.py": '"""Decides."""\n',
    "core/AGENTS.md": "# Core\n\nResponsibility: decides what to count. And more.\n",
    "core/rules.py": (
        '"""Rules."""\n\nfrom dev_org.foundation.state import store\n\n\n'
        "class Rule:\n    def __init__(self) -> None:\n        self.limit = 3\n\n"
        "    def check(self, values: list[int]) -> list[int]:\n"
        "        return [v for v in values if v > self.limit or v < 0]\n\n\n"
        "def run(values: list[int]) -> int:\n    for v in values:\n"
        "        while v > 0:\n            v -= store.add(1)\n    return len(values)\n"
    ),
}


def write_package(checkout: Path) -> None:
    """The small package under ``checkout/src/dev_org``."""
    for name, text in FILES.items():
        path = checkout / "src" / "dev_org" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def printed_document(checkout: Path) -> dict[str, Any]:
    """What ``dev-org quality --json`` prints in ``checkout``, the unstable fields left out."""
    out = io.StringIO()
    with contextlib.chdir(checkout), contextlib.redirect_stdout(out):
        assert quality_cmd.quality_command(argparse.Namespace(json=True)) == 0
    doc = json.loads(out.getvalue())
    return {key: value for key, value in doc.items() if key not in (*UNSTABLE, *ADDED_SINCE)}


def test_the_python_reader_lives_in_one_folder_and_nothing_names_its_old_files() -> None:
    root = Path(__file__).resolve().parents[1]
    agents = root / "src" / "dev_org" / "adapters" / "agents"
    assert sorted(p.name for p in (agents / "quality_python").glob("*.py")) == ["__init__.py", "jobs.py"]
    assert not list(agents.glob("quality_python*.py"))
    here = Path(__file__).resolve()
    sources = [*(root / "src").rglob("*.py"), *(root / "tests").rglob("*.py")]
    stale = [p.name for p in sources if p != here and "quality_python_jobs" in p.read_text(encoding="utf-8")]
    assert stale == []


def test_the_quality_document_is_the_one_printed_before_the_move(tmp_path: Path) -> None:
    write_package(tmp_path)
    assert printed_document(tmp_path) == json.loads(KEPT.read_text(encoding="utf-8"))
