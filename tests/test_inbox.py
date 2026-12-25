"""An issue a stranger opens waits in the owner's inbox (epic #4283).

The epic's third outcome: an issue somebody opens on GitHub without being a
maintainer must not reach a delivery lane until the owner has seen it. These
tests prove the three slices: the selection skips an outside issue that waits
in the inbox with the reason "waits for the owner in the inbox", an accepted
issue becomes eligible like any other while a turned-down one is never picked,
and every change of an issue's inbox state is one journal record naming the
issue, who decided and when.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.core import inbox
from dev_org.core.board import BoardIssue
from dev_org.core.board_loop import BoardLoop
from dev_org.core.log import FileLogStore
from dev_org.core.log.schema import word_for
from dev_org.core.maintainers import Maintainers, project_maintainers

if TYPE_CHECKING:
    import pathlib

#: A ready slice the selection can pick, on a board of one.
_SLICE = BoardIssue(
    external_id="7",
    title="Issue 7",
    labels=frozenset({"ready", "type:delivery", "prio:2"}),
    body=(
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    ),
)

#: A module table whose owner is a maintainer, for the standings tests.
_TABLE = Maintainers(
    module="core.x",
    folder="src/dev_org/core/x/",
    module_expert=None,
    experts=(),
    engine=None,
    owner="roy",
)

#: A second module table owned by a different login, also a maintainer.
_OTHER = Maintainers(
    module="core.y",
    folder="src/dev_org/core/y/",
    module_expert=None,
    experts=(),
    engine=None,
    owner="an-owner",
)


def _run(
    events: list[tuple[str, dict[str, object]]], delivered: list[str], standing: dict[str, str]
) -> BoardLoop:
    """A one-issue loop whose inbox the test hands it."""
    return BoardLoop(
        fetch=lambda: [_SLICE],
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
        inbox=lambda: standing,
    )


def test_an_outside_issue_waits_in_the_inbox() -> None:
    """The selection skips an outside issue with the inbox reason (AC1)."""
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = _run(events, delivered, {"7": inbox.WAITING})

    chosen = loop.run_once()

    assert chosen is None
    assert delivered == []
    skipped = {
        payload["external_id"]: payload["reason"] for kind, payload in events if kind == "loop.skipped"
    }
    assert skipped["7"] == inbox.INBOX_WAIT_REASON


def test_an_accepted_issue_leaves_the_inbox() -> None:
    """An accepted outside issue is eligible like any other (AC2)."""
    delivered: list[str] = []
    loop = _run([], delivered, {"7": inbox.ACCEPTED})

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "7"
    assert delivered == ["7"]


def test_a_turned_down_issue_is_never_picked() -> None:
    """An issue the owner turned down stays out and is never picked (AC2)."""
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = _run(events, delivered, {"7": inbox.TURNED_DOWN})

    assert loop.run_once() is None
    assert delivered == []
    assert not any(kind == "loop.skipped" for kind, _payload in events)  # the owner already saw it


def _unreadable_inbox() -> dict[str, str]:
    """An inbox source whose read fails."""
    message = "journal gone"
    raise OSError(message)


def test_an_unreadable_inbox_picks_nothing() -> None:
    """A broken inbox read fails the look closed, so no stranger slips through."""
    delivered: list[str] = []
    loop = BoardLoop(
        fetch=lambda: [_SLICE],
        deliver=lambda chosen: delivered.append(chosen.external_id),
        inbox=_unreadable_inbox,
    )

    assert loop.run_once() is None
    assert delivered == []


def test_an_inbox_decision_is_journalled(tmp_path: pathlib.Path) -> None:
    """One inbox decision is one record with the issue, who decided and when (AC3)."""
    store = FileLogStore(tmp_path)

    record = inbox.decide(
        store,
        project="example/shop",
        issue=7,
        decision=inbox.ACCEPTED,
        decided_by="the owner",
    )

    assert record.event_type == "inbox.decided"
    assert record.issue == 7
    assert record.payload["decision"] == inbox.ACCEPTED
    assert record.payload["decided_by"] == "the owner"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", record.occurred_at)


def test_a_decision_reads_as_its_word_for_people() -> None:
    """The journal's word for a decision names accepted or turned down (AC3)."""
    assert word_for("inbox.decided", {"decision": inbox.ACCEPTED}) == "accepted"
    assert word_for("inbox.decided", {"decision": inbox.TURNED_DOWN}) == "turned down"


def test_an_outside_issue_waits_until_the_owner_decides() -> None:
    """An issue a non-maintainer opened waits; a maintainer's issue does not."""
    issues = [_SLICE]
    openers = {"7": "a-stranger"}

    waiting = inbox.standings(issues, openers=openers, repo="roy/dev-org", tables=[_TABLE], decisions={})
    assert waiting == {"7": inbox.WAITING}

    accepted = inbox.standings(
        issues, openers=openers, repo="roy/dev-org", tables=[_TABLE], decisions={"7": inbox.ACCEPTED}
    )
    assert accepted == {"7": inbox.ACCEPTED}


def test_a_maintainer_and_the_owner_are_not_outside() -> None:
    """The project owner and a module owner open issues that skip the inbox."""
    issues = [_SLICE]
    tables = [_TABLE, _OTHER]

    for login in ("roy", "an-owner"):
        openers = {"7": login}
        assert inbox.standings(issues, openers=openers, repo="roy/dev-org", tables=tables, decisions={}) == {}


def test_the_owner_is_a_maintainer_of_the_project() -> None:
    """The repo's owner counts as a maintainer, and a module owner does too."""
    names = project_maintainers("roy/dev-org", [_TABLE, _OTHER])
    assert "roy" in names
    assert "an-owner" in names
    assert "a-stranger" not in names
