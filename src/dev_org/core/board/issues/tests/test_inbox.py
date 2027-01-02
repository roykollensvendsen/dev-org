"""An issue from outside waits in the inbox until the owner marks it ready (issue #6774).

The board read marks a stranger's issue ``in_inbox``; the loop never picks
it, and names the inbox as the reason. The owner's own ``ready`` takes it out
of the inbox at the next look. The owner's and dev-org's issues never enter.
"""

from __future__ import annotations

from dataclasses import replace

from dev_org.core.board.issues.backlog_graph.graph import BacklogGraph
from dev_org.core.board.issues.inbox import accept_ready
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.store.backlog_fallback import stored_board
from dev_org.foundation.state.models import BacklogTask, IssueHistory
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_holds import DEVORG_LOGINS, INBOX_REASON, waits_in_inbox

OWNER = "roykollensvendsen"
STRANGER = "someone-else"
LABELS = frozenset({"ready", "type:delivery", "prio:2"})
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/a.py\n\n## Depends on\n\n- nothing\n"
)

Events = list[tuple[str, dict[str, object]]]


def _read(author: str, *, ready_by_owner: bool) -> BoardIssue:
    """One issue as the board read stores it: marked for the inbox by who wrote it."""
    issue = BoardIssue(external_id="7", title="An idea", labels=LABELS, body=BODY)
    return replace(
        issue,
        in_inbox=waits_in_inbox(author, issue.labels, owner=OWNER),
        ready_by_operator=ready_by_owner,
        edited_by_other=not ready_by_owner,
    )


def _loop(board: list[BoardIssue], events: Events, delivered: list[str]) -> BoardLoop:
    return BoardLoop(
        fetch=lambda: list(board),
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )


def _skip_reasons(events: Events) -> str:
    return " ".join(str(payload.get("reason", "")) for kind, payload in events if kind == "loop.skipped")


def test_an_outside_issue_is_held_in_the_inbox_and_not_picked() -> None:
    issue = _read(STRANGER, ready_by_owner=False)
    assert issue.in_inbox
    events: Events = []
    delivered: list[str] = []

    chosen = _loop([issue], events, delivered).run_once()

    assert chosen is None
    assert delivered == []
    assert INBOX_REASON in _skip_reasons(events)


def test_the_stored_copy_keeps_an_outside_issue_in_the_inbox_even_when_ready() -> None:
    history = IssueHistory(author=STRANGER, created_at="2027-01-01T00:00:00Z")
    task = BacklogTask(
        id="t-GH-7", title="An idea", text=BODY, labels=sorted(LABELS), author=STRANGER, history=history
    )

    board = accept_ready(stored_board(lambda: (BacklogGraph.of([task]), 1.0), "down", lambda _k, _p: None))

    assert [issue.in_inbox for issue in board] == [True]


def test_the_owner_marking_it_ready_accepts_an_inbox_issue() -> None:
    board = [_read(STRANGER, ready_by_owner=False)]
    events: Events = []
    delivered: list[str] = []
    loop = _loop(board, events, delivered)
    assert loop.run_once() is None

    board[0] = _read(STRANGER, ready_by_owner=True)  # the owner adds ready again
    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "7"
    assert not chosen.in_inbox
    assert delivered == ["7"]


def test_an_issue_by_the_owner_or_dev_org_skips_the_inbox() -> None:
    for author in (OWNER, *sorted(DEVORG_LOGINS)):
        issue = _read(author, ready_by_owner=True)
        assert not issue.in_inbox, author
        delivered: list[str] = []

        chosen = _loop([issue], [], delivered).run_once()

        assert chosen is not None, author
        assert delivered == ["7"], author
