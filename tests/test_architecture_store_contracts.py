"""One guard: no new file takes the contract for every kind of stored record.

dev-org keeps seven kinds of record (tasks, attempts, events and so on), and
``Store`` in ``dev_org.state`` is the contract that covers them all. Epic #2917
moves each part of dev-org over to small contracts for only the records it
uses. This guard keeps every file but the composition roots from asking for the
whole contract, a file that was narrowed included (issue #2932, issue #2938,
issue #2985). No list excuses a file that is still to be narrowed (issue #3010),
and the shared, MCP and REST entries need no exception either (issue #3039).

The guard looks at ``Store`` alone: a file that names a concrete store, such as
``PostgresStore``, is not counted.
"""

from __future__ import annotations

import ast
import pathlib
import re
from typing import Protocol

from dev_org.state import log_exporter
from dev_org.state.store import EventStore, TaskStore

SRC = pathlib.Path(__file__).parent.parent / "src" / "dev_org"

#: The file that defines ``Store`` and the one that offers it by name. Every
#: other file in ``state`` is held to the rule too (issue #3117).
CONTRACT_FILES = ("state/__init__.py", "state/store.py")

#: The composition roots that must take the whole ``Store`` to hand it on, each
#: with its reason. None does today: the entries take small contracts too.
COMPOSITION_ROOTS: dict[str, str] = {}

#: The entries that were excused until they took small contracts (issue #3039).
NARROWED_ENTRIES = ("service.py", "mcp/service.py", "rest/service.py")

#: Made-up roots for the guard's own tests, so no real entry is needed there.
SAMPLE_ROOTS = {"kept_root.py": "takes it", "lost_root.py": "is gone", "small_root.py": "was narrowed"}


def _names_the_whole_store(node: ast.AST) -> bool:
    """Whether a node imports ``Store`` from dev-org, or reaches it through a module."""
    if isinstance(node, ast.ImportFrom):
        ours = node.level > 0 or (node.module or "").split(".")[0] == "dev_org"
        return ours and any(alias.name == "Store" for alias in node.names)
    return isinstance(node, ast.Attribute) and node.attr == "Store"


def _quoted_in_annotation(node: ast.AST) -> list[ast.AST]:
    """The parts of a node's annotation that reach ``Store`` through a module, in quotes."""
    annotations = [getattr(node, "annotation", None), getattr(node, "returns", None)]
    parts = [part for annotation in annotations if annotation for part in ast.walk(annotation)]
    return [
        part for part in parts if isinstance(part, ast.Constant) and re.search(r"\.Store\b", str(part.value))
    ]


def _line_taking_the_whole_store(source: str) -> int | None:
    """The first line that takes the whole ``Store``, for running or for types only."""
    nodes = list(ast.walk(ast.parse(source)))
    found = [node for node in nodes if _names_the_whole_store(node)]
    for node in nodes:
        found.extend(_quoted_in_annotation(node))
    return min((getattr(node, "lineno", 0) for node in found), default=None)


def _holders(src: pathlib.Path) -> dict[str, int]:
    """Each file but the contract's own that takes the whole ``Store``, with the first line that does."""
    files = {path.relative_to(src).as_posix(): path for path in sorted(src.rglob("*.py"))}
    lines = {
        name: _line_taking_the_whole_store(path.read_text())
        for name, path in files.items()
        if name not in CONTRACT_FILES
    }
    return {name: line for name, line in lines.items() if line is not None}


def _refusals(src: pathlib.Path, roots: dict[str, str] = COMPOSITION_ROOTS) -> list[str]:
    """One message for each file that takes the whole ``Store`` and is no composition root."""
    return [_refusal(name, line) for name, line in _holders(src).items() if name not in roots]


def _needless_roots(src: pathlib.Path, roots: dict[str, str] = COMPOSITION_ROOTS) -> list[str]:
    """The composition roots that do not take the whole ``Store``, so need no exception."""
    return sorted(roots.keys() - _holders(src).keys())


def _refusal(name: str, line: int) -> str:
    """What the author of a new holder is told."""
    return (
        f"{name}:{line} takes the whole Store; take the small contracts for only the records it uses instead"
    )


def _write(src: pathlib.Path, name: str, source: str) -> None:
    """Put one made-up source file in a made-up tree."""
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


def test_a_new_user_of_the_whole_store_is_refused(tmp_path: pathlib.Path) -> None:
    ways_to_take_it = {
        "core/typed.py": ("if TYPE_CHECKING:\n    from dev_org.state.store import Store\n", 2),
        "core/wrapped.py": ("from dev_org.state import (\n    Event,\n    Store as Everything,\n)\n", 1),
        "core/near.py": ("from ..state.store import Store\n", 1),
        "core/dotted.py": ("from dev_org.state import store\n\ndef run(kept: store.Store) -> None: ...\n", 3),
        "core/quoted.py": ("from dev_org.state import store\n\nkept: 'store.Store | None' = None\n", 3),
        "core/returned.py": ("from dev_org.state import store\n\ndef opened() -> 'store.Store': ...\n", 3),
    }
    for name, (source, _line) in ways_to_take_it.items():
        _write(tmp_path, name, source)
    # These two never take the contract.
    _write(tmp_path, "core/narrow.py", "from dev_org.state.store import InMemoryStore, TaskStore\n")
    _write(tmp_path, "core/words.py", '"""Mentions from dev_org.state.store import Store."""\n')

    assert _refusals(tmp_path) == [
        _refusal(name, ways_to_take_it[name][1]) for name in sorted(ways_to_take_it)
    ]


def test_a_new_user_in_the_state_folder_is_refused_too(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "state/new.py", '"""New."""\n\nfrom dev_org.state.store import Store\n')
    _write(tmp_path, "state/near.py", "from .store import Store\n")
    # Only the folder's own two are excused, not files elsewhere with the same names.
    _write(tmp_path, "state/deeper/store.py", "from dev_org.state.store import Store\n")
    for name in CONTRACT_FILES:
        assert (SRC / name).is_file()
        _write(tmp_path, name, "from dev_org.state.store import Store\n")

    assert _refusals(tmp_path) == [
        _refusal("state/deeper/store.py", 1),
        _refusal("state/near.py", 1),
        _refusal("state/new.py", 3),
    ]
    assert _refusal("state/new.py", 3).startswith("state/new.py:3 takes the whole Store")


def test_a_sample_tree_refuses_only_the_new_holder(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "core/new_holder.py", '"""New."""\n\nfrom dev_org.state.store import Store\n')
    _write(tmp_path, "core/small_holder.py", "from dev_org.state.store import TaskStore\n")
    for root in SAMPLE_ROOTS:
        _write(tmp_path, root, "from dev_org.state.store import Store\n")

    (refusal,) = _refusals(tmp_path, SAMPLE_ROOTS)
    assert refusal.startswith("core/new_holder.py:3 ")
    assert "take the small contracts" in refusal


def test_a_file_from_the_old_list_is_refused_with_its_file_and_line(tmp_path: pathlib.Path) -> None:
    source = '"""Once on the list."""\n\nfrom dev_org.state.store import Store\n'
    _write(tmp_path, "core/scheduler.py", source)

    (refusal,) = _refusals(tmp_path)
    assert refusal.startswith("core/scheduler.py:3 takes the whole Store")


def test_only_the_composition_roots_take_the_whole_store() -> None:
    refused = _refusals(SRC)
    assert not refused, "; ".join(refused)


def test_a_composition_root_that_was_narrowed_or_removed_is_needless(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "kept_root.py", "from dev_org.state.store import Store\n")
    _write(tmp_path, "small_root.py", "from dev_org.state.store import TaskStore\n")

    # The one whose file is gone, and the narrowed one.
    assert _needless_roots(tmp_path, SAMPLE_ROOTS) == ["lost_root.py", "small_root.py"]


def test_no_narrowed_entry_is_still_excused(tmp_path: pathlib.Path) -> None:
    excused = COMPOSITION_ROOTS.keys() & set(NARROWED_ENTRIES)
    assert not excused, f"these take small contracts now, so they need no exception: {sorted(excused)}"

    # An entry that slips back to the whole contract is refused like any other file.
    for name in NARROWED_ENTRIES:
        assert (SRC / name).is_file()
        _write(tmp_path, name, "from dev_org.state.store import Store\n")
    assert _refusals(tmp_path) == [_refusal(name, 1) for name in sorted(NARROWED_ENTRIES)]


def test_each_composition_root_still_takes_the_whole_store() -> None:
    needless = _needless_roots(SRC)
    assert not needless, f"take these off COMPOSITION_ROOTS, they need no exception: {needless}"


def test_the_event_export_asks_only_for_issues_and_events() -> None:
    # The class line lists the contracts, and the exporter takes that class (issue #3117).
    assert set(log_exporter.ExportRecords.__bases__) - {Protocol} == {TaskStore, EventStore}
    assert log_exporter.LogExporter.__init__.__annotations__["store"] == "ExportRecords"
    assert _line_taking_the_whole_store((SRC / "state" / "log_exporter.py").read_text()) is None


def test_each_composition_root_gives_its_reason() -> None:
    without_reason = [name for name, reason in COMPOSITION_ROOTS.items() if not reason.strip()]
    assert not without_reason, f"say why each of these opens a store or hands it on: {without_reason}"
