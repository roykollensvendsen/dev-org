"""The engine run reads the delivery wiring through its seams, never by import (issue #4897).

The wiring imports the run to build ``_run_delivery``, so an import the other
way closes the cycle ``attempts -> delivery_wiring -> attempts``.
"""

from __future__ import annotations

import ast
import pathlib
import tomllib

from dev_org import delivery_wiring
from dev_org.attempts import run
from dev_org.follow.trace import read_trace

ATTEMPTS = pathlib.Path(run.__file__).parent
WIRING = "dev_org.delivery_wiring"
HELPERS = ("delivery_clone_remote", "refuse_delivery", "last_check_time", "refused_exit")


def _imported_modules(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def test_the_engine_run_does_not_import_the_delivery_wiring() -> None:
    for path in ATTEMPTS.glob("*.py"):
        assert WIRING not in _imported_modules(path), f"{path.name} imports {WIRING}"
    declared = tomllib.loads((ATTEMPTS / "module.toml").read_text(encoding="utf-8"))
    assert WIRING not in declared["module"]["uses"]
    for name in HELPERS:
        assert callable(getattr(delivery_wiring, name))


def test_the_engine_run_reads_the_trace_through_its_seams_not_the_follow_package() -> None:
    """The trace reader comes in from the wiring (issue #5310), so attempts never reach ``follow``."""
    for path in ATTEMPTS.glob("*.py"):
        reached = {name for name in _imported_modules(path) if name.startswith("dev_org.follow")}
        assert not reached, f"{path.name} imports {sorted(reached)}"
    declared = tomllib.loads((ATTEMPTS / "module.toml").read_text(encoding="utf-8"))
    assert not [name for name in declared["module"]["uses"] if name.startswith("dev_org.follow")]
    assert delivery_wiring.read_trace is read_trace
