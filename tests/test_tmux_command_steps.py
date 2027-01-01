"""What ``dev-org tmux`` prints and answers in each case (issue #2832).

Every case runs through the real command line and a trace file of its own.
What would touch tmux is a stand-in, so no session starts, stops or changes.
"""

from __future__ import annotations

import ast
import json
import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.board.issues.work_view import WorkView
from dev_org.entries.cli import cli_view
from dev_org.entries.commands import tmux
from dev_org.service import settings
from dev_org.service.loop import service, tmux_view

_NONE = "dev-org tmux: no deliveries in flight right now.\n"


class _Sessions:
    """A stand-in for tmux's sessions: it records each clean-up and removes ``ended``."""

    ended: tuple[str, ...] = ()
    cleaned: list[object]

    def __init__(self, **_options: object) -> None:
        """Accept what the command passes; nothing here reaches tmux."""

    def remove_stale(self, active: list[str]) -> tuple[list[str], list[str]]:
        """Record which deliveries were called active, and name the ended ones."""
        self.cleaned.append(active)
        return list(self.ended), []


@pytest.fixture(autouse=True)
def trace(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """An empty log, stand-ins for tmux, and a plain screen 40 characters wide."""
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(_Sessions, "cleaned", [], raising=False)
    monkeypatch.setattr(service, "TmuxSessions", _Sessions)
    monkeypatch.setattr(tmux, "tmux_available", lambda: True)
    monkeypatch.setattr(tmux_view, "reconcile_tmux", lambda _rows: pytest.fail("tmux was updated"))
    monkeypatch.setattr(cli_view, "colour_allowed", lambda: False)
    monkeypatch.setattr(cli_view, "ascii_marks", lambda: True)
    monkeypatch.setattr(cli_view, "view_width", lambda: 40)
    path = tmp_path / "follow.jsonl"
    path.write_text("", encoding="utf-8")
    return path


def _record(trace: pathlib.Path, task: str, title: str, *, age: int, **payload: object) -> None:
    """Add one progress line to the log, ``age`` seconds old."""
    line = {
        "event_type": "task.progress",
        "task_id": task,
        "attempt_id": f"a-{task}",
        "title": title,
        "occurred_at": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
        "payload": payload,
    }
    with trace.open("a", encoding="utf-8") as log:
        log.write(json.dumps(line) + "\n")


def _run(capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of one ``dev-org tmux`` call."""
    capsys.readouterr()
    code = cli.main(["tmux", *words])
    shown = capsys.readouterr()
    return code, shown.out, shown.err


def test_apply_prints_and_answers_as_before(
    trace: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No tmux, an empty log, and one delivery with one warning each keep their words."""
    with monkeypatch.context() as without_tmux:
        without_tmux.setattr(tmux, "tmux_available", lambda: False)
        missing = (
            "dev-org tmux: tmux is not installed (3.2 or newer is needed); "
            "install it with your package manager, for example: sudo apt install tmux\n"
        )
        assert _run(capsys, "--apply") == (1, "", missing)
    assert _Sessions.cleaned == []

    assert _run(capsys, "--apply") == (0, _NONE, "")
    monkeypatch.setattr(_Sessions, "ended", ("devorg-t-1", "devorg-t-2"))
    removed = "dev-org tmux: removed 2 ended delivery session(s).\n"
    assert _run(capsys, "--apply") == (0, removed, "")
    assert _Sessions.cleaned == [[], []]

    updated: list[object] = []

    def reconcile(rows: list[dict[str, object]]) -> tuple[list[str], list[str]]:
        updated.extend(row["task_id"] for row in rows)
        return ["devorg-t-3"], ["no room for a window"]

    monkeypatch.setattr(tmux_view, "reconcile_tmux", reconcile)
    _record(trace, "t-3", "Fix the door", age=0)
    created = "dev-org tmux: created/updated 1 session(s): devorg-t-3\n"
    assert _run(capsys, "--apply") == (0, created, "dev-org tmux: no room for a window\n")
    assert updated == ["t-3"]


def test_the_printed_list_stays_as_before(
    trace: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty log, a log with no deliveries, and every kind of row keep their words."""
    assert _run(capsys) == (0, _NONE, "")

    _record(trace, "t-1", "Show every delivery in a list that fits the screen", age=1200)
    words = "wrote the first half of the list and its tests"
    _record(trace, "t-2", "Fix the door", age=0, agent_reported=True, text=words)
    with monkeypatch.context() as no_rows:
        no_rows.setattr(WorkView, "snapshot", lambda _view: [])
        nothing = "dev-org tmux: read 2 trace events but no work rows; nothing to show\n"
        assert _run(capsys) == (0, nothing, "")

    # The first progress line starts at the edge today; this pins it, it does not endorse it.
    rows = """\
dev-org tmux: 2 delivery(s) in the dev-org group
  devorg-t-1 = quiet
      Show every delivery in a list t...
no verified progress yet
  devorg-t-2 * running
      Fix the door
wrote the first half of the list
      and its tests (claimed)
"""
    assert _run(capsys) == (0, rows, "")
    assert _Sessions.cleaned == []


def test_no_function_here_passes_complexity_ten() -> None:
    """Updating the sessions and drawing the list stay apart, each simple enough to read."""
    tree = ast.parse(pathlib.Path(tmux.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert {"tmux", "_update_sessions", "_print_group"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
