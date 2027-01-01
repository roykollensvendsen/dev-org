"""One guard: no new file takes the contract for every kind of stored record.

dev-org keeps seven kinds of record (tasks, attempts, events and so on), and
``Store`` in ``dev_org.foundation.state`` is the contract that covers them all. Epic #2917
moves each part of dev-org over to small contracts for only the records it
uses. This guard keeps every file from asking for the whole contract, a file
that was narrowed included (issue #2932, issue #2938, issue #2985). Only the
store's own files may take it: the ones that define and offer ``Store``, and the
store that carries it out against a database. That holds inside ``state`` too
(issue #3117, issue #3136). No list excuses a file that is still to be narrowed
(issue #3010), and no entry point needs an exception either (issue #3039).

The guard looks at ``Store`` alone: a file that names a concrete store, such as
``PostgresStore``, is not counted.
"""

from __future__ import annotations

import ast
import pathlib
import re
from typing import Protocol

from dev_org.foundation.state import log_exporter
from dev_org.foundation.state.store import EventStore, Store, TaskStore

SRC = pathlib.Path(__file__).resolve().parents[3]

#: The store's own files: the one that defines ``Store`` and carries it out in
#: memory, the one that offers it by name, and the database store. Every other
#: file in ``state`` is held to the rule too (issue #3117, issue #3136).
STORE_FILES = ("foundation/state/__init__.py", "foundation/state/store.py", "foundation/state/pg/pg_store.py")

#: The entries that were excused until they took small contracts (issue #3039),
#: and the follow view, which reads only events, issues and attempts (issue #3167).
NARROWED_ENTRIES = (
    "service/loop/service.py",
    "entries/api/mcp/service.py",
    "entries/api/rest/service.py",
    "service/journal/follow/steps.py",
    "foundation/state/trace_records/trace.py",
    "service/journal/follow/watch.py",
)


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
    """Each file but the store's own that takes the whole ``Store``, with the first line that does."""
    files = {
        path.relative_to(src).as_posix(): path
        for path in sorted(src.rglob("*.py"))
        if "tests" not in path.relative_to(src).parts
    }
    lines = {
        name: _line_taking_the_whole_store(path.read_text())
        for name, path in files.items()
        if name not in STORE_FILES
    }
    return {name: line for name, line in lines.items() if line is not None}


def _refusals(src: pathlib.Path) -> list[str]:
    """One message for each file but the store's own that takes the whole ``Store``."""
    return [_refusal(name, line) for name, line in _holders(src).items()]


def _small_contracts() -> str:
    """The per-record contracts ``Store`` is made of, read from the class so the list stays true."""
    return ", ".join(base.__name__ for base in Store.__bases__ if base is not Protocol)


def _refusal(name: str, line: int) -> str:
    """What the author of a new holder is told."""
    return (
        f"{name}:{line} takes the whole Store, which only the store's own files may take; "
        f"take the small contracts for only the records it uses instead ({_small_contracts()})"
    )


def _write(src: pathlib.Path, name: str, source: str) -> None:
    """Put one made-up source file in a made-up tree."""
    path = src / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


def test_a_new_user_of_the_whole_store_is_refused(tmp_path: pathlib.Path) -> None:
    ways_to_take_it = {
        "core/typed.py": ("if TYPE_CHECKING:\n    from dev_org.foundation.state.store import Store\n", 2),
        "core/wrapped.py": (
            "from dev_org.foundation.state import (\n    Event,\n    Store as Everything,\n)\n",
            1,
        ),
        "core/near.py": ("from ..state.store import Store\n", 1),
        "core/dotted.py": (
            "from dev_org.foundation.state import store\n\ndef run(kept: store.Store) -> None: ...\n",
            3,
        ),
        "core/quoted.py": (
            "from dev_org.foundation.state import store\n\nkept: 'store.Store | None' = None\n",
            3,
        ),
        "core/returned.py": (
            "from dev_org.foundation.state import store\n\ndef opened() -> 'store.Store': ...\n",
            3,
        ),
    }
    for name, (source, _line) in ways_to_take_it.items():
        _write(tmp_path, name, source)
    # These two never take the contract.
    _write(
        tmp_path, "core/narrow.py", "from dev_org.foundation.state.store import InMemoryStore, TaskStore\n"
    )
    _write(tmp_path, "core/words.py", '"""Mentions from dev_org.foundation.state.store import Store."""\n')

    assert _refusals(tmp_path) == [
        _refusal(name, ways_to_take_it[name][1]) for name in sorted(ways_to_take_it)
    ]


def test_a_new_user_in_the_state_folder_is_refused_too(tmp_path: pathlib.Path) -> None:
    _write(
        tmp_path,
        "foundation/state/new.py",
        '"""New."""\n\nfrom dev_org.foundation.state.store import Store\n',
    )
    _write(tmp_path, "foundation/state/near.py", "from .store import Store\n")
    # Only the store's own files are excused, not files elsewhere with the same names.
    _write(tmp_path, "foundation/state/deeper/store.py", "from dev_org.foundation.state.store import Store\n")
    for name in STORE_FILES:
        assert (SRC / name).is_file()
        _write(tmp_path, name, "from dev_org.foundation.state.store import Store\n")

    assert _refusals(tmp_path) == [
        _refusal("foundation/state/deeper/store.py", 1),
        _refusal("foundation/state/near.py", 1),
        _refusal("foundation/state/new.py", 3),
    ]
    assert _refusal("foundation/state/new.py", 3).startswith(
        "foundation/state/new.py:3 takes the whole Store"
    )


def test_every_other_file_in_the_real_state_folder_is_checked(tmp_path: pathlib.Path) -> None:
    # Copy main's state folder, then make each file but the store's own take the contract.
    state = {
        path.relative_to(SRC).as_posix()
        for path in (SRC / "foundation" / "state").rglob("*.py")
        if "tests" not in path.relative_to(SRC).parts
    } - set(STORE_FILES)
    assert "foundation/state/log_exporter.py" in state
    for name in state | set(STORE_FILES):
        _write(tmp_path, name, "from dev_org.foundation.state.store import Store\n")

    assert _refusals(tmp_path) == [_refusal(name, 1) for name in sorted(state)]


def test_a_file_from_the_old_list_is_refused_with_its_file_and_line(tmp_path: pathlib.Path) -> None:
    source = '"""Once on the list."""\n\nfrom dev_org.foundation.state.store import Store\n'
    _write(tmp_path, "core/scheduler.py", source)

    (refusal,) = _refusals(tmp_path)
    assert refusal.startswith("core/scheduler.py:3 takes the whole Store")
    assert "only the store's own files may take" in refusal


def test_the_refusal_names_the_small_contracts_to_take_instead(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "core/new.py", "from dev_org.foundation.state.store import Store\n")

    (refusal,) = _refusals(tmp_path)
    assert refusal.startswith("core/new.py:1 takes the whole Store")
    for contract in ("TaskStore", "AttemptStore", "EventStore", "KnowledgeStore"):
        assert contract in refusal
    assert "Protocol" not in refusal


def test_only_the_store_s_own_files_take_the_whole_store() -> None:
    refused = _refusals(SRC)
    assert not refused, "; ".join(refused)


def test_an_entry_that_slips_back_to_the_whole_store_is_refused(tmp_path: pathlib.Path) -> None:
    for name in NARROWED_ENTRIES:
        assert (SRC / name).is_file()
        _write(tmp_path, name, "from dev_org.foundation.state.store import Store\n")
    assert _refusals(tmp_path) == [_refusal(name, 1) for name in sorted(NARROWED_ENTRIES)]


def test_the_event_export_asks_only_for_issues_and_events() -> None:
    # The class line lists the contracts, and the exporter takes that class (issue #3117).
    assert set(log_exporter.ExportRecords.__bases__) - {Protocol} == {TaskStore, EventStore}
    assert log_exporter.LogExporter.__init__.__annotations__["store"] == "ExportRecords"
    assert (
        _line_taking_the_whole_store((SRC / "foundation" / "state" / "log_exporter.py").read_text()) is None
    )
