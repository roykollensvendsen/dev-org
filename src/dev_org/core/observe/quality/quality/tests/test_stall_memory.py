"""Reading the stall watch's memory no longer loads the watch (issue #4259).

``follow`` read the open stalls and the rule names through the stall watch,
which imports the merge pass and most of the core, so everything that reads
``follow`` reached all of that. The memory now lives in a module of its own
beside the watch's folder. These tests read the import graph the quality
measure reads, so the edge the propagation cost counts is the one checked.
The flow diagnosis read merge stalls from the trace through the same folder,
so that reader moved beside the diagnosis too.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.quality.quality.measure import import_edges, module_of
from dev_org.core.observe.watch import stall_memory
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service.journal import quality_reading

if TYPE_CHECKING:
    from dev_org.model.contracts.adapter_contracts.language import FileFacts

SRC = Path(__file__).resolve().parents[7] / "src" / "dev_org"
NOW = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)


def _edges(*modules: str) -> dict[tuple[str, str], int]:
    """The import edges between ``modules``, as the quality measure names and counts them."""
    adapter = quality_reading.python_adapter()
    read: dict[str, list[FileFacts]] = {}
    for path in adapter.files(SRC):
        module = module_of(path.relative_to(SRC))
        if module in modules:
            read.setdefault(module, []).append(adapter.read(SRC, path))
    return import_edges(read)


def _imported(path: Path) -> set[str]:
    """Every module name ``path`` imports from."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            names |= {node.module, *(f"{node.module}.{a.name}" for a in node.names)}
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
    return names


def test_the_memory_needs_only_the_folder_list_and_the_watch_keeps_no_copy() -> None:
    edges = _edges("core.observe.watch.stall_memory", "core.observe.watch.stall", "foundation.state")
    assert [dst for src, dst in edges if src == "core.observe.watch.stall_memory"] == ["foundation.state"]
    assert ("core.observe.watch.stall", "core.observe.watch.stall_memory") in edges
    defined = {
        node.name if isinstance(node, ast.FunctionDef) else getattr(node.targets[0], "id", "")
        for node in ast.parse(Path(stall_watch.__file__).read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef | ast.Assign)
    }
    moved = {"open_stalls", "seen_red", "_load", "_save", "_path", "STATE_PATH", "GREEN_NOT_ARMED"}
    assert defined & moved == set()
    assert stall_watch.LIMITS[stall_memory.RED_READY_PR] is stall_memory.RED_READY_PR_LIMIT


def test_no_reader_of_the_stall_memory_loads_the_watch() -> None:
    others = [
        SRC / "entries" / "commands" / "needs.py",
        SRC / "service" / "loop" / "loop_wiring" / "merge_step.py",
    ]
    readers = [*(SRC / "service" / "journal" / "follow").glob("*.py"), *others]
    for reader in readers:
        assert "dev_org.core.observe.watch.stall.watch" not in _imported(reader), reader
    assert "dev_org.core.observe.watch.stall_memory" in _imported(
        SRC / "service" / "journal" / "follow" / "needs.py"
    )


def test_follow_no_longer_reaches_the_stall_folder_through_its_imports() -> None:
    edges = _edges("service.journal.follow", "core.observe.watch.stall", "core.observe.watch.stall_memory")
    assert ("service.journal.follow", "core.observe.watch.stall") not in edges
    assert ("service.journal.follow", "core.observe.watch.stall_memory") in edges


def test_neither_follow_nor_the_flow_diagnosis_reaches_the_stall_watch() -> None:
    """The two edges whose removal lowers the propagation cost by 0.35 points stay gone."""
    edges = _edges(
        "service.journal.follow",
        "core.observe.flow.flow",
        "core.observe.watch.stall",
        "core.observe.watch.stall_memory",
    )
    assert [src for src, dst in edges if dst == "core.observe.watch.stall"] == []
    assert ("core.observe.flow.flow", "core.observe.watch.stall_memory") not in edges


def test_a_stall_the_watch_tends_is_read_back_from_the_memory(tmp_path: Path) -> None:
    path = tmp_path / "stall-watch.json"
    green = stall_watch.Broken(stall_memory.GREEN_NOT_ARMED, "PR #1")
    red = stall_watch.Broken(stall_memory.RED_NOT_HANDED_BACK, "PR #2")
    stall_watch.tend([green, red], NOW, "test", lambda *_: None, path)
    stall_watch.tend([green, red], NOW + timedelta(minutes=30), "test", lambda *_: None, path)
    stalls = stall_memory.open_stalls(NOW + timedelta(minutes=31), path)
    assert sorted(str(s["subject"]) for s in stalls) == ["PR #1", "PR #2"]
    assert [e["subject"] for e in stall_memory.seen_red(path)] == ["PR #2"]
