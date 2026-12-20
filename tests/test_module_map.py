"""The module map stays a plan the slices can follow (issue #1046).

The design note in docs/design/module-map.md plans how dev-org's large files
split into modules. These tests read its tables: every source file over 800
lines is mapped, the proposed modules form no cycle and name only each
other, and the slices wait only for slices the note names, in an order that
can finish.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTE = ROOT / "docs" / "design" / "module-map.md"


def _table(heading: str) -> list[list[str]]:
    """Return the rows of the first table under a level-two heading."""
    lines = NOTE.read_text(encoding="utf-8").splitlines()
    start = lines.index(f"## {heading}")
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
        elif rows:
            break
    return rows[2:]


def _names(cell: str) -> list[str]:
    return [] if cell == "none" else [n.strip() for n in cell.split(",")]


def _has_cycle(graph: dict[str, list[str]]) -> list[str]:
    seen: set[str] = set()
    path: list[str] = []

    def visit(node: str) -> list[str]:
        if node in path:
            return [*path[path.index(node) :], node]
        if node in seen:
            return []
        path.append(node)
        for nxt in graph[node]:
            found = visit(nxt)
            if found:
                return found
        path.pop()
        seen.add(node)
        return []

    for node in graph:
        found = visit(node)
        if found:
            return found
    return []


def _large_files() -> set[str]:
    """Return the source files over 800 lines in this checkout."""
    return {
        str(p.relative_to(ROOT))
        for p in (ROOT / "src" / "dev_org").rglob("*.py")
        if len(p.read_text(encoding="utf-8").splitlines()) > 800
    }


def test_every_source_file_over_800_lines_is_mapped() -> None:
    mapped = {row[0] for row in _table("Files over 800 lines")}
    modules = {row[0] for row in _table("Proposed modules")}
    large = _large_files()
    assert large <= mapped, f"not in the module map: {sorted(large - mapped)}"
    for row in _table("Files over 800 lines"):
        assert set(_names(row[2])) <= modules, row


def test_large_file_table_names_no_file_already_under_800_lines() -> None:
    """A row for a file that has shrunk gives a false picture (issue #2254)."""
    mapped = {row[0] for row in _table("Files over 800 lines")}
    stale = mapped - _large_files()
    assert not stale, f"under 800 lines now, remove from the map: {sorted(stale)}"


def test_proposed_modules_name_each_other_and_form_no_cycle() -> None:
    rows = _table("Proposed modules")
    graph = {row[0]: _names(row[3]) for row in rows}
    for row in rows:
        name = row[0]
        assert all(row[1:5]), f"{name} lacks a folder, sentence or tests"
        assert set(graph[name]) <= set(graph), f"{name} may use an unknown module"
    assert not _has_cycle(graph), _has_cycle(graph)


def test_core_modules_use_no_adapter_or_composition_module() -> None:
    rows = _table("Proposed modules")
    core = {row[0] for row in rows if row[1].startswith("src/dev_org/core/")}
    outer = {row[0] for row in rows if not row[1].startswith("src/dev_org/core/")}
    allowed_outer = {"state", "policy", "agents-contract"}
    for row in rows:
        if row[0] in core:
            bad = set(_names(row[3])) & (outer - allowed_outer)
            assert not bad, f"core module {row[0]} uses {sorted(bad)}"


def test_slices_wait_only_for_named_slices_in_an_order_that_finishes() -> None:
    rows = _table("Slices in delivery order")
    graph = {row[0]: _names(row[3]) for row in rows}
    for name, waits in graph.items():
        assert set(waits) <= set(graph), f"{name} waits for an unknown slice"
    assert not _has_cycle(graph), _has_cycle(graph)
