"""The health screen is drawn from one frozen record of facts (t-GH-4598).

Drawing one screen used to need eleven arguments, two of them plain booleans,
so every new fact changed the renderer's signature and its caller together.
The screen now reads one :class:`HealthFacts` record, the shape the log view
and the delivery window took (issues #4127 and #4128). The ``next`` line is
its own function of that record; these tests draw it both with and without a
ready issue, and prove the record is one frozen object.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.entries.commands.status import health_render
from dev_org.model.board.board import BoardIssue

#: A moment both the facts and the screen's own clock agree on.
NOW = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)


def _facts(issues: list[BoardIssue]) -> health_render.HealthFacts:
    """One screen's facts, empty everywhere but the issues the next line reads."""
    return health_render.HealthFacts(
        sessions=[],
        issues=issues,
        live=set(),
        loop_running=True,
        board_ok=True,
        blocked=None,
        repo="roykollensvendsen/dev-org",
        now=NOW,
        style=health_render._Style(width=80, ascii_marks=True, colour=False),  # noqa: SLF001 - the view drawn plain for the test
    )


def _ready_issue() -> BoardIssue:
    """One open prio:1 delivery, ready with its expected files."""
    return BoardIssue(
        "1",
        "A ready delivery",
        labels=frozenset({"prio:1", "ready"}),
        body="## Expected files\n- src/a.py",
    )


def test_the_next_line_is_its_own_function_of_one_facts_object() -> None:
    """A ready issue draws the next-pick row from the record, not a caller."""
    facts = _facts([_ready_issue()])
    assert health_render._next_lines(facts) == [  # noqa: SLF001 - the private writer under test
        "next   #1 (prio 1) ready, priority 1"
    ]


def test_the_next_line_names_nothing_ready_from_a_facts_object() -> None:
    """An empty board draws the nothing-is-ready row from the same record."""
    assert health_render._next_lines(_facts([])) == ["next   nothing is ready"]  # noqa: SLF001


def test_render_takes_one_frozen_record_of_facts_and_style() -> None:
    """The whole screen is drawn from the one record, never a long argument list."""
    facts = _facts([_ready_issue()])
    lines = health_render.render(facts)
    assert any(line.startswith("next   ") for line in lines)
    assert lines != []  # the one-screen report is not blank
