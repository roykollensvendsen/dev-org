"""An idle spell no relief rule explains files one lesson issue (issues #3645 and #3787).

The idle watch names a spell with ``flow.idle`` once lanes stood free past the
limit while ready issues waited. When no relief rule acts on the kind of item
they wait on, the board loop files one ``prio:1`` lesson, and a later spell with
the same blocker comments on it instead of opening another. The loop is the one
lesson writer: the second writer of issue #3637 was removed (issue #3787).
"""

from __future__ import annotations

import inspect
import json
from typing import TYPE_CHECKING

from tests.test_idle_relief_record import WAITING, LateLabeller, issue

from dev_org.commands import flow_lessons, work
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall.idle import IDLE_LIMIT_S, blocker_kind, unexplained

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


Events = list[tuple[str, dict[str, object]]]
BLOCKER = "no acceptance criteria"


class Board:
    """The lesson board: the open issues by label, and what was filed or commented."""

    def __init__(self, *, broken: bool = False) -> None:
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []
        self.broken = broken

    def open_issues_labelled(self, label: str) -> list[dict[str, object]]:
        if self.broken:
            msg = "board unreachable"
            raise RuntimeError(msg)
        return [
            {"number": c["number"], "title": c["title"]} for c in self.created if label in str(c["labels"])
        ]

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        del milestone
        number = str(3700 + len(self.created))
        self.created.append({"number": number, "title": title, "body": body, "labels": labels})
        return number

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _unclear(number: str) -> BoardIssue:
    """A ready issue the loop skips with a reason that names no issue: no criteria."""
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body="## Why\n\nNeeded.\n",
        dependencies={},
    )


def _run(board_issues: list[BoardIssue], lessons: Board, events: Events, *, groom: bool = False) -> None:
    """One loop run of six passes, a third of the idle limit apart, filing lessons on ``lessons``."""
    now = [0.0]
    loop = BoardLoop(
        fetch=lambda: list(board_issues),
        deliver=lambda chosen: chosen.external_id,
        on_event=lambda kind, payload: events.append((kind, payload)),
        clock=lambda: now[0],
    )
    loop.lesson_board = lambda: lessons
    if groom:
        loop.idle_groom = LateLabeller(board_issues, now)
    loop.run(max_cycles=6, sleep=lambda s: now.__setitem__(0, now[0] + s), interval_s=IDLE_LIMIT_S / 3)


def _trace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A trace holding the skips the spell grew from, where the excerpt is read."""
    path = tmp_path / "follow.jsonl"
    record = {"event": "loop.skipped", "external_id": "3801", "reason": BLOCKER}
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    monkeypatch.setattr(stall_lesson, "trace_path", lambda: path)


def _kinds(events: Events, prefix: str) -> list[str]:
    return [kind for kind, _ in events if kind.startswith(prefix)]


def test_an_unexplained_idle_spell_files_one_lesson(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The real loop: past the limit on a blocker no rule covers, one prio:1 lesson names it all."""
    _trace(tmp_path, monkeypatch)
    lessons = Board()
    events: Events = []
    _run([_unclear("3801"), _unclear("3802")], lessons, events)

    assert _kinds(events, "flow.") == ["flow.idle", "flow.lesson_filed"]
    assert len(lessons.created) == 1
    filed = lessons.created[0]
    assert filed["labels"] == ("prio:1", "needs:human", "type:delivery")
    body = str(filed["body"])
    assert f"- Blocker: {BLOCKER}" in body
    assert "- Waiting issues: #3801, #3802" in body
    assert "- Free lanes: 2" in body
    assert '"external_id": "3801"' in body.split("## Trace excerpt", 1)[1]
    assert dict(events)["flow.lesson_filed"]["issue"] == "issue #3700"


def test_a_repeated_idle_spell_comments_on_the_open_lesson(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second spell with the same blocker kind, after a restart, comments on the open lesson."""
    _trace(tmp_path, monkeypatch)
    lessons = Board()
    first: Events = []
    second: Events = []
    _run([_unclear("3801")], lessons, first)
    _run([_unclear("3805"), _unclear("3806")], lessons, second)

    assert _kinds(second, "flow.lesson") == ["flow.lesson_commented"]
    assert len(lessons.created) == 1
    assert [number for number, _ in lessons.comments] == ["3700"]
    assert "#3805, #3806" in lessons.comments[0][1]


def test_a_relieved_spell_files_no_lesson() -> None:
    """A spell on an issue a relief rule lifts files none; a broken board records the failure only."""
    assert not unexplained({"blocker": "#3325"})
    assert unexplained({"blocker": "PR #3345"})
    assert blocker_kind("PR #3345") == "pr"
    relieved_board = [*(issue(n, "ready", depends="3325") for n in WAITING), issue("3325")]
    lessons = Board()
    events: Events = []
    _run(relieved_board, lessons, events, groom=True)
    assert _kinds(events, "flow.") == ["flow.idle", "flow.relieved", "flow.idle_ended"]
    assert not lessons.created
    assert not lessons.comments

    broken = Board(broken=True)
    failed: Events = []
    _run([_unclear("3801")], broken, failed)
    kinds = [kind for kind, _ in failed]
    assert _kinds(failed, "flow.") == ["flow.idle", "flow.lesson_failed"]
    assert dict(failed)["flow.lesson_failed"]["error"] == "board unreachable"
    assert "loop.skipped" in kinds[kinds.index("flow.lesson_failed") :]


def test_one_spell_through_the_loop_files_one_lesson_and_a_later_one_comments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the work command's wiring, a spell files one lesson; the next on its blocker comments."""
    assert not hasattr(flow_lessons, "idle_lesson_sink")
    assert "idle_lesson_sink" not in inspect.getsource(work)
    _trace(tmp_path, monkeypatch)
    lessons = Board()
    first: Events = []
    second: Events = []
    _run([_unclear("3801"), _unclear("3802")], lessons, first)
    _run([_unclear("3801"), _unclear("3802")], lessons, second)

    assert _kinds(first, "flow.lesson") == ["flow.lesson_filed"]
    assert _kinds(second, "flow.lesson") == ["flow.lesson_commented"]
    assert len(lessons.created) == 1
    assert [number for number, _ in lessons.comments] == ["3700"]
