"""Which sessions a trace still shows as running, read line by line (issue #2688)."""

from __future__ import annotations

import ast
import json
import re
import tomllib
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents import quality_python
from dev_org.core.delivery.steps import delivery as delivery_runner
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import propagation
from dev_org.core.run.sessions import live_sessions
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.contracts.adapter_contracts.language import FileFacts

ROOT = Path(__file__).parent.parent


def _line(event_type: str, task_id: str, minute: int) -> str:
    """One whole trace line, written at the given minute."""
    record = {
        "event_type": event_type,
        "task_id": task_id,
        "attempt_id": f"a-{task_id}",
        "occurred_at": f"2026-12-22T10:{minute:02d}:00+00:00",
    }
    return json.dumps(record)


def _open_tasks(lines: list[str]) -> list[object]:
    """The task ids of the open sessions, in the order they are reported."""
    live = live_sessions.open_sessions(
        lines,
        open_markers=frozenset({"session.started"}),
        close_markers=frozenset({"session.ended"}),
        epoch_of=lambda value: int(datetime.fromisoformat(str(value)).timestamp()),
    )
    return [marker["task_id"] for marker in live]


def test_a_half_written_line_does_not_hide_the_open_session() -> None:
    """A cut-off line is passed over, wherever it stands among the good lines."""
    cut_off = _line("session.ended", "t-1", 3)[:40]
    assert _open_tasks([_line("session.started", "t-1", 1), cut_off]) == ["t-1"]
    assert _open_tasks([cut_off, _line("session.started", "t-1", 1)]) == ["t-1"]


def test_a_bare_closing_record_closes_every_session_before_it() -> None:
    """Only sessions opened after a closing record without a task id stay open, oldest first."""
    before = [_line("session.started", "t-1", 1), _line("session.started", "t-2", 2)]
    bare_close = _line("session.ended", "", 3)
    after = [_line("session.started", "t-4", 5), _line("session.started", "t-3", 4)]
    assert _open_tasks(before) == ["t-1", "t-2"]
    assert _open_tasks([*before, bare_close]) == []
    assert _open_tasks([*before, bare_close, *after]) == ["t-3", "t-4"]


def _imports(path: Path) -> set[str]:
    """Every module a Python file imports from, by its dotted name."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    plain = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    return names | plain


def test_the_loop_reads_the_live_session_without_the_delivery_package() -> None:
    """Loop start and stop read the trace here, and never pull in the delivery runner (issue #4486)."""
    assert vars(loop_start)["live_engine_session_from_trace"] is live_sessions.live_engine_session_from_trace
    package = Path(loop_start.__file__).parent
    reached = set().union(*(_imports(path) for path in package.glob("*.py")))
    assert {name for name in reached if name.startswith("dev_org.core.delivery.steps.delivery")} == set()
    delivery = Path(live_sessions.__file__).parents[3] / "core" / "delivery" / "steps" / "delivery"
    assert not (delivery / "live_session.py").exists()


def test_loop_control_declares_the_live_sessions_module_and_not_the_runner() -> None:
    """The module list loop control may import names the reader's home, never the delivery runner."""
    manifest = Path(loop_start.__file__).parents[3] / "service" / "loop" / "loop_control" / "module.toml"
    uses = set(tomllib.loads(manifest.read_text(encoding="utf-8"))["module"]["uses"])
    assert live_sessions.__name__ in uses
    assert delivery_runner.__name__ not in uses


def test_every_caller_takes_the_live_session_reader_from_its_new_place() -> None:
    """The delivery package no longer offers the reader, and each import of it names the new file."""
    reader = live_sessions.live_engine_session_from_trace.__name__
    assert not hasattr(delivery_runner, reader)
    sources = [
        path for path in ROOT.glob("src/**/*.py") if "tests" not in path.relative_to(ROOT / "src").parts
    ]
    callers = [*sources, *ROOT.glob("scripts/*.sh"), *ROOT.glob("scripts/*.py")]
    pattern = re.compile(rf"^\s*from (\S+) import .*\b{reader}\b", re.MULTILINE)
    named = {
        path.relative_to(ROOT).as_posix(): pattern.findall(path.read_text(encoding="utf-8"))
        for path in callers
    }
    assert {name: places for name, places in named.items() if places} == {
        "src/dev_org/service/loop/loop_control/start.py": [live_sessions.__name__],
        "scripts/night-watch.sh": [live_sessions.__name__],
    }


def _propagation_cost(edges: Iterable[tuple[str, str]], modules: set[str]) -> float:
    """The system's propagation cost, in percent, for these imports between modules."""
    adjacency: dict[str, set[str]] = {}
    for importer, imported in edges:
        adjacency.setdefault(importer, set()).add(imported)
    cost = propagation.cost(propagation.reach(adjacency, modules).values(), len(modules))
    assert cost is not None
    return cost


def test_importing_the_delivery_package_again_would_raise_the_propagation_cost() -> None:
    """Putting the old import back would cost the system about 0.1 points (issue #4486)."""
    package = ROOT / "src" / "dev_org"
    adapter = quality_python.PythonAdapter()
    read: dict[str, list[FileFacts]] = {}
    for path in adapter.files(package):
        module = quality.module_of(path.relative_to(package))
        read.setdefault(module, []).append(adapter.read(package, path))
    edges = set(quality.import_edges(read))
    old_import = ("service.loop.loop_control", "core.delivery.steps.delivery")
    assert set(old_import) <= set(read)
    assert old_import not in edges
    saved = _propagation_cost(edges | {old_import}, set(read)) - _propagation_cost(edges, set(read))
    assert saved >= 0.05


def test_the_live_session_is_the_oldest_one_still_open(tmp_path: Path) -> None:
    """The trace reader names the oldest open session, and nothing when the trace is missing."""
    trace = tmp_path / "follow.jsonl"
    trace.write_text("\n".join([_line("session.started", "t-2", 2), _line("loop.picked", "t-1", 1)]) + "\n")
    session = live_sessions.live_engine_session_from_trace(trace)
    assert session is not None
    assert (session["task_id"], session["marker"]) == ("t-1", "loop.picked")
    assert live_sessions.live_engine_session_from_trace(tmp_path / "missing.jsonl") is None


def test_reading_open_sessions_stays_within_complexity_ten() -> None:
    """Each function is measured the way the quality report measures it."""
    tree = ast.parse(Path(live_sessions.__file__).read_text(encoding="utf-8"))
    functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
    measured = {node.name: quality_python.complexity(node) for node in functions}
    assert "open_sessions" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}
