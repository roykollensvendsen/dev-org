"""One guard: no new file takes the contract for every kind of stored record.

dev-org keeps seven kinds of record (tasks, attempts, events and so on), and
``Store`` in ``dev_org.state`` is the contract that covers them all. Epic #2917
moves each part of dev-org over to small contracts for only the records it
uses. This guard keeps new files from asking for the whole contract meanwhile
(issue #2932, issue #2938).

A listed file that no longer takes ``Store`` passes, so a delivery that narrows
one need not edit the list, and several can run at the same time. The guard
looks at ``Store`` alone: a file that names a concrete store, such as
``PostgresStore``, is not counted.
"""

from __future__ import annotations

import ast
import pathlib
import re

SRC = pathlib.Path(__file__).parent.parent / "src" / "dev_org"

#: The composition roots: the places that open a store and hand it on, or are
#: handed one for a whole entry (ADR-DEV-013, ADR-DEV-014). Each has a reason.
COMPOSITION_ROOTS: dict[str, str] = {
    "service.py": "opens the durable store and hands it to the use cases that every entry shares",
    "mcp/service.py": "the MCP entry: hands its one store on to the shared use cases (ADR-DEV-013)",
    "rest/service.py": "the REST entry: hands its one store on to the shared use cases (ADR-DEV-014)",
}

#: The files that took the whole ``Store`` when this guard was written, and are
#: still to be narrowed by epic #2917. Never add a file here.
STILL_TO_NARROW = frozenset(
    {
        "attempts/settle.py",
        "commands/answer.py",
        "commands/graph.py",
        "commands/graph_detail.py",
        "commands/next.py",
        "commands/status/gather.py",
        "commands/status/show_gather.py",
        "commands/transcript.py",
        "core/activation.py",
        "core/candidate.py",
        "core/ci_waiting.py",
        "core/comm.py",
        "core/evaluation.py",
        "core/flow/events.py",
        "core/handover.py",
        "core/lifecycle.py",
        "core/message_channel.py",
        "core/node_lease.py",
        "core/queue_insight.py",
        "core/scheduler.py",
        "core/session_registry.py",
        "core/snapshot.py",
        "core/work_view.py",
        "gateway/a2a.py",
        "knowledge/memory.py",
        "loop_wiring/merge_pass.py",
        "reconcilers.py",
    }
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


def _refusals(src: pathlib.Path, still_to_narrow: frozenset[str] = STILL_TO_NARROW) -> list[str]:
    """One message for each unlisted file outside ``state`` that takes the whole ``Store``, with its line."""
    allowed = still_to_narrow | COMPOSITION_ROOTS.keys()
    files = {path.relative_to(src).as_posix(): path for path in sorted(src.rglob("*.py"))}
    lines = {
        name: _line_taking_the_whole_store(path.read_text())
        for name, path in files.items()
        if not name.startswith("state/") and name not in allowed
    }
    return [_refusal(name, line) for name, line in lines.items() if line is not None]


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
    # The state module owns the contract, and these two never take it.
    _write(tmp_path, "state/new.py", "from dev_org.state.store import Store\n")
    _write(tmp_path, "core/narrow.py", "from dev_org.state.store import InMemoryStore, TaskStore\n")
    _write(tmp_path, "core/words.py", '"""Mentions from dev_org.state.store import Store."""\n')

    assert _refusals(tmp_path) == [
        _refusal(name, ways_to_take_it[name][1]) for name in sorted(ways_to_take_it)
    ]


def test_a_sample_tree_refuses_only_the_new_holder(tmp_path: pathlib.Path) -> None:
    _write(tmp_path, "core/new_holder.py", '"""New."""\n\nfrom dev_org.state.store import Store\n')
    _write(tmp_path, "core/small_holder.py", "from dev_org.state.store import TaskStore\n")
    # On the list of files still to narrow: one narrowed already, one not yet.
    _write(tmp_path, "core/listed_narrowed.py", "from dev_org.state.store import TaskStore\n")
    _write(tmp_path, "core/listed_whole.py", "from dev_org.state.store import Store\n")
    listed = frozenset({"core/listed_narrowed.py", "core/listed_whole.py"})

    (refusal,) = _refusals(tmp_path, listed)
    assert refusal.startswith("core/new_holder.py:3 ")
    assert "take the small contracts" in refusal


def test_an_empty_list_leaves_only_the_composition_roots(tmp_path: pathlib.Path) -> None:
    for name in ("core/holder.py", "service.py"):
        _write(tmp_path, name, "from dev_org.state.store import Store\n")

    assert _refusals(tmp_path, frozenset()) == [_refusal("core/holder.py", 1)]


def test_only_the_listed_files_take_the_whole_store() -> None:
    refused = _refusals(SRC)
    assert not refused, "; ".join(refused)


def test_each_composition_root_gives_its_reason() -> None:
    without_reason = [name for name, reason in COMPOSITION_ROOTS.items() if not reason.strip()]
    assert not without_reason, f"say why each of these opens a store or hands it on: {without_reason}"
    in_both = STILL_TO_NARROW & COMPOSITION_ROOTS.keys()
    assert not in_both, f"a composition root is not a file still to narrow: {sorted(in_both)}"
