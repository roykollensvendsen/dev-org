"""Issue #3681: the groomer's ``ready`` label on a waited-on issue is recorded as a relief.

The idle groom step labels a blocker ``ready`` once it passes the ready
check (issue #3606). It now records one ``flow.relieved`` with rule
``blocker_never_ready``, and its undo removes only a label it added.
"""

from __future__ import annotations

from dev_org.core.observe.flow.flow.ready_blocker_relief import RULE, UNDONE
from dev_org.core.observe.watch.idle_watch.idle_relief import check_relieved
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.entries.commands.work.groom_apply import standing_applier
from dev_org.model.backlog.backlog_groom import GroomNeed, serve_groom_needs
from dev_org.model.board.board import BoardIssue

BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. One.\n\n"
    "## Expected files\n\n- src/f{n}.py\n\n## Depends on\n\n{depends}\n"
)
WAITERS = ["3600", "3601", "3602"]
Events = list[tuple[str, dict[str, object]]]


def issue(number: str, *labels: str, depends: str = "") -> BoardIssue:
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset({"type:delivery", "prio:2", *labels}),
        body=BODY.format(n=number, depends=f"- #{depends}" if depends else "- nothing"),
        dependencies={depends: "open"} if depends else {},
    )


class Board:
    """A board double that records label writes, and can refuse them."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.added: list[tuple[str, str]] = []
        self.removed: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        if self.fail:
            message = "GitHub refused the label"
            raise RuntimeError(message)
        self.added.append((external_id, label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        self.removed.append((external_id, label))


def _never_propose(need: GroomNeed) -> bool:
    raise AssertionError(need)


def _round(board: Board) -> tuple[GroomNeed | None, Events, object]:
    """One groom round over three ready issues waiting on the unlabelled issue 3325."""
    issues = [*(issue(n, "ready", depends="3325") for n in WAITERS), issue("3325")]
    events: Events = []
    apply = standing_applier(lambda: board)  # type: ignore[arg-type, return-value]

    def propose(need: GroomNeed) -> bool:
        return _never_propose(need)

    step = GroomStep(propose, apply=apply)  # the step carries its applier (issue #3673)
    done = serve_groom_needs(issues, step, lambda k, p: events.append((k, p)))
    return done, events, apply


def _relieved(events: Events) -> list[dict[str, object]]:
    return [payload for kind, payload in events if kind == "flow.relieved"]


def test_a_blocker_marked_ready_records_one_relief_with_its_waiters() -> None:
    board = Board()
    done, events, _ = _round(board)

    assert done is not None
    assert board.added == [("3325", "ready")]
    [relief] = _relieved(events)
    check_relieved(relief)
    assert relief["rule"] == RULE == "blocker_never_ready"
    assert relief["item"] == "3325"
    assert relief["frees"] == WAITERS
    assert relief["evidence"]["ready_check"] == "passed"  # type: ignore[index]
    assert [kind for kind, _ in events] == ["flow.relieved", "backlog.blocker_ready"]


def test_undoing_a_ready_relief_removes_only_the_label_it_added() -> None:
    board = Board()
    _, _, apply = _round(board)
    undone: Events = []

    assert apply.undo("3325", lambda k, p: undone.append((k, p)))  # type: ignore[attr-defined]
    assert board.removed == [("3325", "ready")]
    assert undone == [(UNDONE, {"rule": RULE, "item": "3325", "removed": "ready"})]

    # 3600 was labelled ready by a person, and the undo leaves it alone.
    assert not apply.undo("3600", lambda k, p: undone.append((k, p)))  # type: ignore[attr-defined]
    assert not apply.undo("3325", lambda k, p: undone.append((k, p)))  # type: ignore[attr-defined]
    assert board.removed == [("3325", "ready")]
    assert len(undone) == 1


def test_a_failed_ready_mark_records_no_relief() -> None:
    board = Board(fail=True)
    done, events, apply = _round(board)

    assert done is None  # the round carried on to its end
    assert _relieved(events) == []
    assert ("backlog.groom_failed", events[0][1]) == events[0]
    assert not apply.undo("3325", lambda *_: None)  # type: ignore[attr-defined]
