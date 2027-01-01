"""A red or sent-back pull request is fixed before new work starts (issue #6675).

On 01.01 five of the loop's own pull requests were red or drafted, some for
over four hours, while the loop kept picking new issues for every free lane.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import Review, ReviewRetry, SentBack
from dev_org.entries.commands import status as status_module
from dev_org.model.board.board import BoardIssue, pick
from dev_org.service import settings

if TYPE_CHECKING:
    import pytest


def _body(path: str) -> str:
    return (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- nothing\n"
    )


def _issue(number: str, prio: int, path: str, *, has_open_pr: bool = False) -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"ready", "type:delivery", f"prio:{prio}"}),
        has_open_pr=has_open_pr,
        body=_body(path),
    )


RED = Review(
    state="CHANGES_REQUESTED", submitted_at="2027-01-01T11:42:00Z", body="CI is red.", review_id="c1"
)


class _Board:
    """A loop on a board where issue #6641 is delivered, then drafted red, as a new issue appears."""

    def __init__(self) -> None:
        self.board = [_issue("6641", 2, "src/a.py")]
        self.delivered: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(fetch=lambda: list(self.board), deliver=self._deliver, on_event=self._note)
        self.loop.review_retry = ReviewRetry(source=self._sent_back)

    def _deliver(self, chosen: BoardIssue) -> object:
        self.delivered.append(chosen.external_id)
        self.board = [_issue("6641", 2, "src/a.py", has_open_pr=True), _issue("6650", 1, "src/b.py")]
        return {"pr": "6642", "draft": True}

    def _sent_back(self, issue: BoardIssue) -> SentBack | None:
        return SentBack(pr="6642", review=RED) if issue.external_id == "6641" else None

    def _note(self, kind: str, payload: dict[str, object]) -> None:
        self.events.append((kind, payload))


def test_a_free_lane_fixes_the_red_pull_request_before_a_new_issue() -> None:
    """The red PR's issue has the lower priority, yet it goes first; the new issue follows."""
    run = _Board()
    run.loop.run_once()  # delivers issue #6641, whose PR then turns red and is drafted
    run.loop.run_once()
    assert run.delivered == ["6641", "6641"]


def test_the_pick_order_puts_a_sent_back_fix_before_any_new_issue() -> None:
    new = _issue("10", 1, "src/b.py")
    fix = replace(_issue("20", 3, "src/a.py"), continues_own_pr=True)
    chosen = pick([new, fix])
    assert chosen is not None
    assert chosen.external_id == "20"


RED_PRS = {"6632": "6633", "6641": "6642", "6646": "6647"}
HOLD_WORDS = "wait for a fix first: PR #6633, PR #6642, PR #6647"


class _Pile:
    """A loop whose board holds three red pull requests of its own and one new issue."""

    def __init__(self, red: dict[str, str]) -> None:
        self.red = red
        self.board = [_issue(number, 2, f"src/{number}.py", has_open_pr=True) for number in red]
        self.board.append(_issue("6680", 1, "src/new.py"))
        self.delivered: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []
        self.loop = BoardLoop(
            fetch=lambda: list(self.board),
            deliver=lambda chosen: self.delivered.append(chosen.external_id),
            on_event=lambda k, p: self.events.append((k, p)),
        )
        self.loop.review_retry = ReviewRetry(source=self._sent_back)

    def _sent_back(self, issue: BoardIssue) -> SentBack | None:
        pr = self.red.get(issue.external_id)
        return None if pr is None else SentBack(pr=pr, review=RED)

    def said(self, kind: str) -> list[dict[str, object]]:
        return [payload for event, payload in self.events if event == kind]

    def why_new_waits(self) -> list[str]:
        return [str(p["reason"]) for p in self.said("loop.skipped") if p["external_id"] == "6680"]


def test_three_waiting_fixes_hold_every_new_issue_and_journal_the_hold() -> None:
    run = _Pile(RED_PRS)
    run.loop.run_once()
    assert run.delivered[0] in RED_PRS
    held = run.said("loop.held_for_fixes")
    assert [payload["prs"] for payload in held] == [["6633", "6642", "6647"]]
    assert any(HOLD_WORDS in reason for reason in run.why_new_waits())
    assert "6680" not in run.delivered


def test_two_waiting_fixes_leave_the_new_issue_unheld() -> None:
    run = _Pile({key: pr for key, pr in RED_PRS.items() if key != "6646"})
    run.loop.run_once()
    assert run.said("loop.held_for_fixes") == []
    assert not any("fix first" in reason for reason in run.why_new_waits())


def _trace_event(kind: str, at: datetime, payload: dict[str, object] | None = None) -> None:
    """Append one event to the trace the loop writes."""
    record = {
        "event_type": kind,
        "source": "dev-org-loop",
        "occurred_at": at.isoformat(),
        "payload": payload or {},
    }
    with (settings.CONFIG_DIR / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write(json.dumps(record) + "\n")


def _status_lines(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> list[str]:
    """What ``dev-org status`` prints over an empty board and log, with the trace as written."""
    monkeypatch.setattr(status_module, "_board", lambda _repo: [])
    monkeypatch.setattr(status_module, "_store", object)
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    return capsys.readouterr().out.splitlines()


HELD: dict[str, object] = {
    "prs": ["6633", "6642", "6647"],
    "issues": ["6632", "6641", "6646"],
    "reason": "three wait",
}


def test_status_shows_the_hold_for_fixes_until_it_clears(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    held_at = datetime.now(UTC) - timedelta(minutes=10)
    _trace_event("loop.started", held_at - timedelta(hours=1))
    _trace_event("loop.held_for_fixes", held_at, HELD)
    words = "new issues held until these are fixed: PR #6633, PR #6642, PR #6647"
    assert words in _status_lines(monkeypatch, capsys)
    _trace_event("loop.fixes_cleared", held_at + timedelta(minutes=5), {"waiting": 2})
    assert words not in _status_lines(monkeypatch, capsys)
