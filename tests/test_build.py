"""The build: the candidate's board, its start, and the slices written on it.

GEN-R14 builds generation N+1 in a new repository with no code, the hub's
one project while the build runs (DEL-R9), starting when the owner marks its
first slice ready (GEN-E17). GEN-R47 writes the build's slices as issues on
the new board before the build: a session writes them, the record says who
wrote them and how many were rewritten, and an operator's edit to a slice
body after it was marked ready is a step-in (GEN-R25). GEN-R15 says each
slice names in its criteria the rules and examples it builds. These tests
pin the frame: what a build is, when it starts, and how its slices are
written and kept on the record.
"""

from __future__ import annotations

import pytest

from dev_org.core.generation.build.build import (
    GenRecord,
    build_start,
    first_slice_ready,
    hub_projects,
)
from dev_org.core.generation.build.slicing import (
    REWRITTEN,
    STEP_IN,
    BuildSlice,
    SliceRewrite,
    changes_since_written,
    labels_for_build_slice,
    render_slice_body,
    write_slices,
)
from dev_org.model.slices.slice_parser import parse_slice

#: A build slice in the shape of GEN-E18's first slice (#2).
HELP_SLICE = BuildSlice(
    title="Help and not built",
    short_name="help and not built",
    why="Every command the top-level help names must answer, and one not built yet must say so.",
    criteria=(
        "CLI-E12 passes as a test: the top-level help and the help of say.",
        "CLI-R32 holds: a command not built yet prints its error and exits 5.",
    ),
    out_of_scope="What each command does: later slices build them one by one.",
    expected_files=("src/devorg/cli.py", "tests/test_help.py"),
    rules=("CLI-E12", "CLI-R32"),
)


class InMemoryBoard:
    """An in-memory board behind the SliceBoard and BuildBoard contracts."""

    def __init__(self) -> None:
        """An empty new board starting issue numbers at 2 (the epic is #1)."""
        self.issues: list[dict[str, object]] = []
        self.next_number = 2
        self.writes: list[str] = []

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue and record the write."""
        self.writes.append(f"create {title!r} labels={tuple(labels)} milestone={milestone!r}")
        number = str(self.next_number)
        self.next_number += 1
        self.issues.append(
            {
                "external_id": number,
                "number": number,
                "title": title,
                "body": body,
                "labels": list(labels),
                "milestone": milestone,
            }
        )
        return number

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return the open issues in the common work model."""
        return [dict(row) for row in self.issues]

    def seed(self, *, number: str, title: str, body: str, labels: tuple[str, ...] = ()) -> None:
        """Add one pre-existing issue (e.g. the epic, or a ready slice)."""
        self.issues.append(
            {"external_id": number, "number": number, "title": title, "body": body, "labels": list(labels)}
        )


# -- GEN-R14: the build's own frame ------------------------------------------


def test_a_generation_is_built_from_the_one_before_it():
    record = GenRecord(generation=2, parent=1, candidate="devorg")
    assert record.generation == 2
    assert record.parent == 1
    assert record.candidate == "devorg"


def test_a_generation_cannot_build_at_or_before_its_parent():
    with pytest.raises(ValueError, match="a build always builds a higher generation"):
        GenRecord(generation=1, parent=1)


def test_the_build_name_is_settled_as_devorg():
    assert GenRecord(generation=2, parent=1).candidate == "devorg"


# -- GEN-E17 / DEL-R9: when the build starts ----------------------------------


def test_first_slice_ready_ignores_epics_and_reads_deliveries():
    board = InMemoryBoard()
    board.seed(number="1", title="Build devorg", body="", labels=("type:epic",))
    board.seed(number="2", title="Help", body="", labels=("type:delivery", "ready", "prio:1"))
    assert first_slice_ready(board.fetch_changes()) == "2"


def test_first_slice_ready_returns_none_before_the_owner_marks_one():
    board = InMemoryBoard()
    board.seed(number="1", title="Build devorg", body="", labels=("type:epic",))
    # A delivery with no ready label is written but not started.
    board.seed(number="2", title="Help", body="", labels=("type:delivery", "prio:1"))
    assert first_slice_ready(board.fetch_changes()) is None


def test_an_epic_never_counts_as_a_ready_slice():
    board = InMemoryBoard()
    board.seed(number="1", title="Build devorg", body="", labels=("type:epic", "ready"))
    assert first_slice_ready(board.fetch_changes()) is None


def test_build_start_when_the_first_slice_is_ready_and_one_project_runs():
    board = InMemoryBoard()
    board.seed(number="1", title="Build devorg", body="", labels=("type:epic",))
    board.seed(number="2", title="Help", body="", labels=("type:delivery", "ready"))
    start = build_start(board, configured_projects=["devorg"])
    assert start.started is True
    assert "devorg" in start.reason
    assert "#2" in start.reason


def test_build_start_waits_when_no_slice_is_ready():
    board = InMemoryBoard()
    board.seed(number="1", title="Build devorg", body="", labels=("type:epic",))
    start = build_start(board, configured_projects=["devorg"])
    assert start.started is False
    assert "not marked the first slice ready" in start.reason


def test_build_start_refuses_a_second_project():
    # DEL-R9: while the build runs the new repository is the hub's one project.
    board = InMemoryBoard()
    board.seed(number="2", title="Help", body="", labels=("type:delivery", "ready"))
    start = build_start(board, configured_projects=["devorg", "roykollensvendsen/dev-org"])
    assert start.started is False
    assert "DEL-R9 allows only" in start.reason


def test_hub_projects_names_one_project_or_says_what_is_wrong():
    ok, project = hub_projects(["devorg"])
    assert ok is True
    assert project == "devorg"
    ok, reason = hub_projects([])
    assert ok is False
    assert "no project" in reason
    ok, reason = hub_projects(["a", "b"])
    assert ok is False
    assert "DEL-R9 allows only" in reason


# -- GEN-R47: writing the slices on the new board ----------------------------


def test_write_slices_writes_gen_e18_bodies_with_delivery_labels():
    board = InMemoryBoard()
    written = write_slices(board, slices=[HELP_SLICE], written_by="parent session", epic=1)
    assert written.by == "parent session"
    assert written.created[0][1] == "Help and not built"
    assert board.writes[0].startswith("create 'Help and not built'")
    assert "type:delivery" in board.writes[0]
    # The default does not mark ready: the owner marks the first slices ready.
    assert "ready" not in board.writes[0]


def test_a_slice_body_names_the_rules_it_builds_in_its_criteria():
    body = render_slice_body(epic=1, slice_=HELP_SLICE)
    assert body.startswith("Part of epic #1\n\nShort name: help and not built")
    assert "CLI-E12 passes as a test" in body
    assert "- src/devorg/cli.py" in body
    # The body reads back through the BOARD-R4 parser.
    form = parse_slice(body)
    assert form.epic == 1
    assert form.short_name == "help and not built"
    assert len(form.criteria) == 2
    assert form.expected_files == ("src/devorg/cli.py", "tests/test_help.py")
    assert form.depends_on == ()


def test_write_slices_can_mark_ready_when_carrying_out_the_owner():
    board = InMemoryBoard()
    write_slices(board, slices=[HELP_SLICE], written_by="parent session", epic=1, mark_ready=True)
    assert "ready" in board.writes[0]


def test_a_slice_can_depend_on_another_issue():
    later = BuildSlice(
        title="A later slice",
        short_name="a later slice",
        why="It builds on the first slice.",
        criteria=("GEN-R5 holds.",),
        expected_files=("src/devorg/x.py",),
        depends_on=(2,),
    )
    body = render_slice_body(epic=1, slice_=later)
    form = parse_slice(body)
    assert form.depends_on == (2,)


# -- GEN-R47 / GEN-R25: rewrites and step-ins on the record ------------------


def test_changes_since_written_counts_a_rewrite_before_ready():
    board = InMemoryBoard()
    written = write_slices(board, slices=[HELP_SLICE], written_by="parent session", epic=1)
    # The build rewrites the slice before it takes it up (not marked ready).
    board.issues[0]["body"] += "\nA line added by the build."
    rewrites = changes_since_written(board, written)
    assert rewrites == (SliceRewrite(issue=2, title="Help and not built", reason=REWRITTEN),)


def test_an_operator_edit_to_a_ready_slice_is_a_step_in():
    board = InMemoryBoard()
    written = write_slices(
        board,
        slices=[HELP_SLICE],
        written_by="parent session",
        epic=1,
        mark_ready=True,
    )
    # The operator edits the ready slice's body after it was marked ready.
    board.issues[0]["body"] += "\nAn operator's hand."
    rewrites = changes_since_written(board, written)
    assert rewrites == (SliceRewrite(issue=2, title="Help and not built", reason=STEP_IN),)


def test_an_unchanged_slice_reports_no_rewrite():
    board = InMemoryBoard()
    written = write_slices(board, slices=[HELP_SLICE], written_by="parent session", epic=1)
    rewrites = changes_since_written(board, written)
    assert rewrites == ()


def test_labels_for_a_build_slice_keep_ready_off_by_default():
    assert labels_for_build_slice() == ("type:delivery",)
    assert labels_for_build_slice(priority=1) == ("type:delivery", "prio:1")
    assert labels_for_build_slice(priority=1, ready=True) == ("type:delivery", "prio:1", "ready")
