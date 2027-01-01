"""The loop asks the repeat guard before each step and delivery (issue #2027)."""

from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.loop import BoardLoop
from dev_org.core.board.loop.repeat_guard import TITLE_MARK
from dev_org.entries.commands.work import repeat_wiring
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class StandInBoard:
    """A board that keeps the issues it files in memory."""

    def __init__(self) -> None:
        """Start with no issue filed."""
        self.filed: dict[str, str] = {}

    def open_issue_titled(self, mark: str) -> str | None:
        """The filed issue whose title starts with the mark."""
        return next((n for n, title in self.filed.items() if title.startswith(mark)), None)

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        """Keep the issue; return its number."""
        del body, labels
        number = str(100 + len(self.filed))
        self.filed[number] = title
        return number


def test_fourth_round_skips_the_repeating_step_and_files_one_issue() -> None:
    board = StandInBoard()
    events: list[tuple[str, dict[str, object]]] = []

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    guard = repeat_wiring.for_loop(record, lambda: board)
    runs: list[int] = []

    def merge_pass() -> None:
        runs.append(1)
        msg = "rebase of PR #7 conflicts at src/a.py"
        raise RuntimeError(msg)

    loop = BoardLoop(
        fetch=list, deliver=lambda _issue: None, on_event=guard.sink(record), merge_pass=merge_pass
    )
    repeat_wiring.guard_loop(loop, guard)

    loop.run(max_cycles=4, interval_s=0, sleep=lambda _s: None)

    assert len(runs) == 3
    assert len(board.filed) == 1
    assert next(iter(board.filed.values())).startswith(f"{TITLE_MARK}: merge_pass")
    kinds = [kind for kind, _payload in events]
    assert kinds.count("loop.merge_failed") == 3
    assert kinds.count("repeat.stopped") == 1
    assert (
        "repeat.skipped",
        {"step": "merge_pass", "subject": "step:merge_pass", "reason": "stopped after 3 same endings"},
    ) in events


def test_a_stopped_delivery_is_not_picked_again() -> None:
    board = StandInBoard()
    guard = repeat_wiring.for_loop(lambda _k, _p: None, lambda: board)
    tries: list[str] = []

    def deliver(issue: BoardIssue) -> None:
        tries.append(issue.external_id)
        msg = "engine connection closed"
        raise RuntimeError(msg)

    wrapped = guard.delivering(deliver)
    select = guard.selecting(lambda issues, **_kw: issues[0] if issues else None)

    issue = BoardIssue(external_id="42", title="A step that keeps failing")
    for _ in range(3):
        with contextlib.suppress(RuntimeError):
            wrapped(issue)
    assert select([issue]) is None
    assert tries == ["42", "42", "42"]
    assert len(board.filed) == 1


def test_dry_run_names_what_the_guard_refuses(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    record = {"event_type": "merge.conflict_returned", "payload": {"pr": "9", "hunks": ["src/a.py"]}}
    trace.write_text("\n".join(json.dumps(record) for _ in range(3)) + "\n", encoding="utf-8")

    lines = repeat_wiring.dry_run_lines(trace)

    assert lines == [
        "  repeat guard refuses merge.conflict_returned on pr:9: the same outcome 3 times (src/a.py)"
    ]
