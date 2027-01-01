"""The line the log keeps when a look at the board starts nothing (issue #2451).

LOG-R7 says what the line holds. The reason is ``files_overlap`` when a
waiting issue shares files with a delivery this run started, and
``nothing_ready`` otherwise.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.board.loop.board_loop import BoardLoop, lanes
from dev_org.core.observe.log.log import FileLogStore, LoopLog

if TYPE_CHECKING:
    import pytest

    from dev_org.model.board.board import BoardIssue


class _LoopRunningIssue11(BoardLoop):
    """The real loop, with one running delivery: issue 11, which holds ``src/a.py``."""

    def __init__(self, log: LoopLog | None) -> None:
        super().__init__(fetch=list, deliver=lambda _issue: None, log=log)
        self._running_issues = [11]
        self._running_files = [frozenset({"src/a.py"})]

    def start_nothing(self, candidates: list[BoardIssue]) -> None:
        """End a look that started none of these waiting issues."""
        self._write_idle(candidates)


def _idle_payload(folder: pathlib.Path, candidates: list[BoardIssue]) -> dict[str, object]:
    """The payload of the one idle line written for these waiting issues."""
    log = LoopLog(FileLogStore(folder), "example/shop")
    _LoopRunningIssue11(log).start_nothing(candidates)
    (line,) = [record for record in log.store.read_all() if record.event_type == "loop.idle"]
    return dict(line.payload)


def test_the_idle_line_names_overlap_before_nothing_ready(tmp_path: pathlib.Path) -> None:
    """A shared file is the reason given first, and an issue with no number is never named."""
    shares = issue("12", body="- src/a.py\n")
    shares_unnumbered = issue("draft", body="- src/a.py\n")
    apart = issue("13", body="- src/b.py\n")
    apart_too = issue("14", body="- src/c.py\n")

    overlap = _idle_payload(tmp_path / "overlap", [apart, shares_unnumbered, shares])
    nothing = _idle_payload(tmp_path / "nothing", [apart, shares_unnumbered, apart_too])

    assert overlap == {
        "reason": "files_overlap",
        "waiting": [12],
        "held_by": [11],
        "running": [11],
        "repeat": False,
    }
    assert nothing == {
        "reason": "nothing_ready",
        "waiting": [13, 14],
        "held_by": [],
        "running": [11],
        "repeat": False,
    }


def test_the_idle_line_is_not_written_without_a_log(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no log configured the writer raises nothing and writes nothing, even when files overlap."""
    written: list[dict[str, object]] = []
    monkeypatch.setattr(LoopLog, "idle", lambda _log, **line: written.append(line))
    loop = _LoopRunningIssue11(None)

    loop.start_nothing([issue("12", body="- src/a.py\n")])

    assert loop.log is None
    assert written == []


def test_the_idle_line_writer_and_its_search_stay_simple() -> None:
    """The writer stays at complexity 10 or less and its search under 10, as the ratchet counts."""
    tree = ast.parse(pathlib.Path(lanes.__file__).read_text(encoding="utf-8"))
    counted = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert counted["_write_idle"] <= 10
    assert counted["overlapping_issues"] < 10
