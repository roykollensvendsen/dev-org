"""The merge step reads no kind of dev-org's records, only the state folder paths.

Issue #3231 (epic #2917): each area of dev-org should take only the small
contract for the records it calls, never the whole record store. The merge
step keeps its own durable state in its own file and calls none of the
record contracts, so from the state layer it may use only the folder paths in
``dev_org.foundation.state.forms``. These tests hold that line: the quality measure lists
no merge file as taking the whole store, the merge sources and their tests
import nothing else from the state layer, and the loop still hands the merge
service its real durable state.
"""

from __future__ import annotations

import ast
import inspect
import tomllib
from pathlib import Path

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history
from dev_org.service.loop.loop_wiring import merge_pass

ROOT = Path(__file__).resolve().parents[1]


def _moved_test(name: str) -> Path:
    """The place of a test file: in its module's own tests folder, or in the shared one."""
    root = Path(__file__).resolve().parents[1]
    (path,) = (
        p for p in (*(root / "src").rglob(name), *(root / "tests").glob(name)) if p.parent.name == "tests"
    )
    return path


PACKAGE = ROOT / "src" / "dev_org"
MERGE = PACKAGE / "core" / "merge" / "steps" / "merge"
MERGE_TESTS = ("test_merge_gates.py", "test_merge_conflicts.py")
STATE_ALLOWED = frozenset({"dev_org.foundation.state.forms"})


def _state_imports(source: str) -> set[str]:
    """Every dev_org.foundation.state name a source text imports, as a dotted name."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("dev_org.foundation.state"):
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.startswith("dev_org.foundation.state"))
    return found


def _outside_forms(names: set[str]) -> set[str]:
    return {name for name in names if name not in STATE_ALLOWED}


def test_no_merge_file_takes_the_whole_store() -> None:
    adapter = PythonAdapter()
    facts = [adapter.read(PACKAGE, path) for path in adapter.files(PACKAGE)]
    taking = history.whole_store(facts)
    assert taking is not None
    assert [path for path in taking if path.startswith("core/merge/steps/merge/")] == []


def test_merge_sources_use_only_the_state_folder_paths() -> None:
    used = {p.name: _outside_forms(_state_imports(p.read_text())) for p in MERGE.glob("*.py")}
    assert {name: names for name, names in used.items() if names} == {}


def test_merge_module_declares_only_the_state_folder_paths() -> None:
    uses = tomllib.loads((MERGE / "module.toml").read_text())["module"]["uses"]
    assert [use for use in uses if use.startswith("dev_org.foundation.state")] == [
        "dev_org.foundation.state.forms"
    ]


def test_merge_tests_need_no_whole_store_double() -> None:
    used = {name: _state_imports(_moved_test(name).read_text()) for name in MERGE_TESTS}
    assert {name: names for name, names in used.items() if names} == {}


def test_loop_hands_the_merge_service_its_real_state() -> None:
    source = inspect.getsource(merge_pass)
    assert "MergeStateStore()" in source
    # The loop's pass builds its service through the merge door (issue #3832).
    assert "door.service(adapter, store" in source
