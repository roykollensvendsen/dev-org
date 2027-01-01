"""The engine run reads the delivery wiring through its seams, never by import (issue #4897).

The wiring imports the run to build ``_run_delivery``, so an import the other
way closes the cycle ``attempts -> delivery_wiring -> attempts``.
"""

from __future__ import annotations

import ast
import pathlib
import tomllib

from dev_org.foundation.state.trace_records.trace import read_trace
from dev_org.service.delivery import attempt_time, delivery_wiring
from dev_org.service.delivery.attempts import run

ATTEMPTS = pathlib.Path(run.__file__).parent
WIRING = "dev_org.service.delivery.delivery_wiring"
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


#: What the wiring binds for the engine run instead (issue #5310).
TRACE_MODULES = ("dev_org.service.journal.follow", "dev_org.service.delivery.attempt_time")


def _reaches_the_trace(name: str) -> bool:
    return name.startswith(TRACE_MODULES)


def test_the_engine_run_reads_the_trace_through_its_seams_not_the_follow_package() -> None:
    """The wiring hands in the attempt time, its trace reader bound, so attempts never reach ``follow``."""
    for path in ATTEMPTS.glob("*.py"):
        reached = sorted(filter(_reaches_the_trace, _imported_modules(path)))
        assert not reached, f"{path.name} imports {reached}"
    declared = tomllib.loads((ATTEMPTS / "module.toml").read_text(encoding="utf-8"))
    assert not list(filter(_reaches_the_trace, declared["module"]["uses"]))
    assert delivery_wiring.issue_attempt_time.func is attempt_time.for_issue
    assert delivery_wiring.issue_attempt_time.keywords == {"read": read_trace}
