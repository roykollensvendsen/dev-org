"""Two small helpers take their one name each from a small shared file.

``hub_facts`` needs the refusal error and ``reconcilers`` needs the test for
a delivery branch. Both names live in small core files; the delivery runner
only passes them on, so importing the runner made each helper lean on a
part that changes far more often than it does (issue #3410).
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

ROOT = pathlib.Path(__file__).parent.parent
PACKAGE = ROOT / "src" / "dev_org"
HELPERS = ("service/hosts/hub_facts.py", "service/loop/reconcilers.py")
RUNNER = "dev_org.core.delivery.steps.delivery"


def _imported(path: pathlib.Path) -> set[str]:
    """Every module the file names in an import, type-checking imports included."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def _is_runner(name: str) -> bool:
    return name == RUNNER or name.startswith(RUNNER + ".")


def test_the_helpers_do_not_import_the_delivery_runner() -> None:
    for helper in HELPERS:
        found = sorted(n for n in _imported(PACKAGE / helper) if _is_runner(n))
        assert not found, f"{helper} imports the delivery runner: {found}"


def test_hub_facts_has_no_stability_break_to_the_runner() -> None:
    doc = quality.measure(PACKAGE, adapter=PythonAdapter())
    breaks = [e for e in doc["sdp"] if e["from"] == "hub_facts" and _is_runner(f"dev_org.{e['to']}")]
    assert breaks == []
