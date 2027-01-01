"""The module map stays a plan the slices can follow (issue #1046).

The design note in docs/design/module-map.md plans how dev-org's large files
split into modules. These tests read its tables: every source file over 800
lines is mapped, the proposed modules form no cycle and name only each
other, the slices wait only for slices the note names, in an order that
can finish, and no slice is called open once its issue is closed.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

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
    """Return the source files over 800 lines in this checkout (a module's own tests left out)."""
    package = ROOT / "src" / "dev_org"
    return {
        str(p.relative_to(ROOT))
        for p in package.rglob("*.py")
        if "tests" not in p.relative_to(package).parts
        and len(p.read_text(encoding="utf-8").splitlines()) > 800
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
    # The core's own folder and the layers below it (ADR-DEV-047): model/ holds what core/ shared.
    inner = ("src/dev_org/core/", "src/dev_org/model/", "src/dev_org/foundation/")
    outer = {row[0] for row in rows if not row[1].startswith(inner)}
    allowed_outer = {"state", "policy", "agents-contract"}
    for row in rows:
        if row[0] in core:
            bad = set(_names(row[3])) & (outer - allowed_outer)
            assert not bad, f"core module {row[0]} uses {sorted(bad)}"


def _open_rows(rows: list[list[str]]) -> list[tuple[str, int]]:
    """Return (slice, issue) for every row whose Issue column says open."""
    found: list[tuple[str, int]] = []
    for row in rows:
        match = re.fullmatch(r"open: issue #(\d+)", row[4])
        if match:
            found.append((row[0], int(match.group(1))))
    return found


def _stale_open_rows(rows: list[list[str]], state_of: Callable[[int], str]) -> list[str]:
    """Name each slice still called open whose issue is closed (issue #2445)."""
    return [
        f"slice {name} says open, but issue #{number} is closed"
        for name, number in _open_rows(rows)
        if state_of(number) == "CLOSED"
    ]


def _gh_issue_state(number: int) -> str:
    out = subprocess.run(
        ["gh", "issue", "view", str(number), "--json", "state", "--jq", ".state"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if out.returncode != 0:
        pytest.skip(f"gh could not read issue #{number}: {out.stderr.strip()}")
    return out.stdout.strip()


def test_stale_open_row_is_named_with_its_slice_and_issue() -> None:
    rows = [
        ["S12", "m", "f", "S8", "open: issue #2267"],
        ["S13", "m", "f", "S12", "open: issue #2303"],
        ["D8", "m", "f", "D7", "done: issue #2326"],
    ]
    states = {2267: "CLOSED", 2303: "OPEN"}
    found = _stale_open_rows(rows, states.__getitem__)
    assert found == ["slice S12 says open, but issue #2267 is closed"]


def test_no_slice_says_open_for_a_closed_issue() -> None:
    """The table is the plan epic #1026 follows, so it agrees with the board."""
    rows = _table("Slices in delivery order")
    if _open_rows(rows) and shutil.which("gh") is None:
        pytest.skip("gh is not installed, so the issues' states cannot be read")
    stale = _stale_open_rows(rows, _gh_issue_state)
    assert not stale, "; ".join(stale)


MODULE_LIST = "### Where the modules sit inside the large files"


def _module_list_text() -> str:
    """Return the section that says where each module sits on main."""
    text = NOTE.read_text(encoding="utf-8")
    start = text.index(MODULE_LIST)
    end = text.find("\n## ", start)
    return text[start:] if end == -1 else text[start:end]


def _missing_paths(section: str, root: Path) -> list[str]:
    """Name each `src/dev_org/...` path in the section that is not on disk."""
    paths = re.findall(r"`(src/dev_org/[^`\s]*)`", section)
    return sorted({p for p in paths if not (root / p).exists()})


def test_a_missing_path_in_the_module_list_is_named(tmp_path: Path) -> None:
    (tmp_path / "src" / "dev_org" / "follow").mkdir(parents=True)
    section = "`src/dev_org/follow/` and `src/dev_org/gone.py`"
    assert _missing_paths(section, tmp_path) == ["src/dev_org/gone.py"]


def test_the_module_list_names_only_paths_that_exist() -> None:
    """The list sends readers to real places on this checkout (issue #2536)."""
    section = _module_list_text()
    assert "src/dev_org/" in section
    missing = _missing_paths(section, ROOT)
    assert not missing, f"the module list names missing paths: {missing}"


SHORTCUT_NOTE = ROOT / "docs" / "design" / "shortcut-imports.md"


def test_the_shortcut_note_names_only_paths_that_exist() -> None:
    """Each shortcut and front door the note names is a real place (issue #3506)."""
    text = SHORTCUT_NOTE.read_text(encoding="utf-8")
    assert "src/dev_org/entries/commands/" in text
    missing = _missing_paths(text, ROOT)
    assert not missing, f"the shortcut note names missing paths: {missing}"


def test_slices_wait_only_for_named_slices_in_an_order_that_finishes() -> None:
    rows = _table("Slices in delivery order")
    graph = {row[0]: _names(row[3]) for row in rows}
    for name, waits in graph.items():
        assert set(waits) <= set(graph), f"{name} waits for an unknown slice"
    assert not _has_cycle(graph), _has_cycle(graph)
