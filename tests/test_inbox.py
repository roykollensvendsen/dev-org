"""An issue from outside waits in the owner's inbox until the owner lets it in (issue #4376)."""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.inbox import ACCEPTED, DECLINED, INBOX_EVENT, INBOX_REASON, Inbox
from dev_org.core.maintainers import Maintainers, project_maintainers

OWNER = "roykollensvendsen"
STRANGER = "a-stranger"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/{name}.py\n\n## Depends on\n\n- nothing\n"
)

Events = list[tuple[str, dict[str, object]]]


def _issue(number: str, author: str) -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    body = BODY.format(name=f"file{number}")
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, author=author)


def _inbox() -> Inbox:
    table = Maintainers("m", "src/m/", None, (), None, OWNER)
    return Inbox(maintainers=project_maintainers([table]))


def _look(board: list[BoardIssue], inbox: Inbox) -> tuple[BoardIssue | None, Events]:
    events: Events = []
    loop = BoardLoop(
        fetch=lambda: board,
        deliver=lambda _chosen: None,
        on_event=lambda kind, payload: events.append((kind, payload)),
    )
    loop.inbox = inbox
    return loop.run_once(), events


def _reasons(events: Events) -> dict[str, list[str]]:
    reasons: dict[str, list[str]] = {}
    for kind, payload in events:
        if kind == "loop.skipped":
            reasons.setdefault(str(payload["external_id"]), []).append(str(payload["reason"]))
    return reasons


def test_an_outside_issue_waits_in_the_inbox() -> None:
    inbox = _inbox()
    outside = _issue("7", STRANGER)

    chosen, events = _look([outside], inbox)

    assert inbox.is_outside(outside)
    assert chosen is None
    assert _reasons(events) == {"7": [INBOX_REASON]}


def test_an_owner_issue_and_an_unknown_author_never_wait() -> None:
    inbox = _inbox()
    unknown = BoardIssue(external_id="8", title="x")
    assert not inbox.waits(_issue("7", OWNER))
    assert not inbox.waits(unknown)


def test_an_accepted_issue_leaves_the_inbox() -> None:
    inbox = _inbox()
    accepted, declined = _issue("7", STRANGER), _issue("8", STRANGER)
    inbox.decide(accepted, ACCEPTED, by=OWNER, project="dev-org")
    inbox.decide(declined, DECLINED, by=OWNER, project="dev-org")

    first, events = _look([accepted, declined], inbox)
    second, _ = _look([declined], inbox)

    assert first is not None
    assert first.external_id == "7"
    assert _reasons(events)["8"] == [INBOX_REASON]
    assert second is None


def test_an_inbox_decision_is_journalled() -> None:
    inbox = _inbox()
    at = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)

    record = inbox.decide(_issue("7", STRANGER), ACCEPTED, by=OWNER, project="dev-org", at=at)

    assert record.event_type == INBOX_EVENT
    assert record.issue == 7
    assert record.payload == {"state": ACCEPTED, "by": OWNER, "decided_at": "2026-12-25T09:30:00Z"}
    assert record.text == f"accepted by {OWNER}"
    fresh = _inbox()
    fresh.replay([record])
    assert not fresh.waits(_issue("7", STRANGER))
