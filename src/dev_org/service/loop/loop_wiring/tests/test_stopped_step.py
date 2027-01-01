"""The idle groomer reads a stopped issue from the board and writes its choice back (issue #4109)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from dev_org.core.plan.groom.idle_groom_round import groom_after_empty_look
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring.stopped_step import BoardStopped, diagnosis, kept_work

BODY = (
    "## Why\n\nA coupling.\n\n## Acceptance criteria\n\n"
    "- [ ] 1. Proved by tests/test_a.py::test_one.\n- [ ] 2. Proved by tests/test_b.py::test_two.\n"
)
NOTE = (
    "**Needs you: stopped.** #2094 failed 3 of 3 attempts, so dev-org starts no more.\n\n"
    "Its branch `devorg/2094-cut-a-coupling` is pushed, so the work can be read."
)


class _Board:
    def __init__(self, comments: list[str]) -> None:
        self.comments = comments
        self.written: list[tuple[str, object]] = []

    def issue_comments(self, external_id: str) -> list[str]:
        del external_id
        return self.comments

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id
        self.written.append(("comment", body))

    def add_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.written.append(("add", label))

    def remove_issue_label(self, external_id: str, label: str) -> None:
        del external_id
        self.written.append(("remove", label))

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        del external_id
        self.written.append(("update", fields))


_TESTS = ("tests/test_a.py::test_one", "tests/test_b.py::test_two")


class _FakeMain(BoardStopped):
    """The adapter with main faked: only the tests in ``on_main`` are there."""

    def __init__(self, board: _Board, on_main: set[str]) -> None:
        super().__init__(lambda: board, Path())
        self.there = on_main
        self.fake = board

    def evidence(self, issue: BoardIssue) -> tuple[str, ...]:
        del issue
        return tuple(f"`{test}` is on main" if test in self.there else "" for test in _TESTS)

    def allow(self, number: str, allowed: int) -> None:
        """The attempt ledger is the repository's own, so the fake writes it on the board's list."""
        self.fake.written.append(("allow", f"{number}:{allowed}"))


class _Step:
    """The idle groom step as the loop wires it, with a fake board and main."""

    def __init__(self, board: _Board, on_main: set[str]) -> None:
        stopped = _FakeMain(board, on_main)
        self.read_stopped, self.write_stopped = stopped.read_stopped, stopped.write_stopped

    def __call__(self, need: object) -> bool:
        del need
        return False


def _groom(comments: list[str], on_main: set[str]) -> list[tuple[str, object]]:
    board = _Board(comments)
    issue = BoardIssue(
        external_id="GH-2094", title="Cut a coupling", labels=frozenset({"stopped"}), body=BODY
    )
    events: list[tuple[str, dict[str, object]]] = []
    step = _Step(board, on_main)
    groom_after_empty_look([issue], step, lambda kind, data: events.append((kind, data)), lane_free=True)
    assert any(kind == "backlog.stopped_groomed" for kind, _ in events)
    return board.written


def test_a_recorded_stop_whose_work_is_on_main_is_closed_naming_the_kept_branch() -> None:
    written = _groom(["The engine stopped with `engine-stops-early`.", NOTE], set(_TESTS))
    assert ("update", {"state": "closed"}) in written
    assert ("remove", "stopped") in written
    comment = str(written[0][1])
    assert "`devorg/2094-cut-a-coupling`" in comment
    assert "tests/test_a.py::test_one" in comment


def test_a_recorded_stop_with_work_left_is_rewritten_for_one_last_attempt() -> None:
    written = _groom(["Criterion 1 is done; `engine-stops-early`.", NOTE], {_TESTS[0]})
    bodies = [fields for kind, fields in written if kind == "update"]
    assert len(bodies) == 1
    assert "## Earlier attempts" in str(bodies[0])
    assert "Start from it" in str(bodies[0])
    assert ("add", "ready") in written
    assert ("remove", "stopped") in written
    assert ("allow", "GH-2094:1") in written


def test_a_recorded_stop_that_ran_out_of_time_is_handed_to_the_split() -> None:
    written = _groom(["Every attempt hit `ran-out-of-time`.", NOTE], set())
    assert ("add", "needs:split") in written
    assert ("remove", "stopped") in written
    assert all(kind != "update" for kind, _ in written)


def test_the_facts_are_read_from_the_newest_comment_and_kept_tag() -> None:
    tagged = "Work saved.\n<!-- devorg:saved-tag partial/2094-3 -->"
    assert diagnosis(["`timeout`", "`engine-stops-early`"]) == "engine-stops-early"
    assert diagnosis(["no code"]) == "attempts-failed"
    assert kept_work([NOTE, tagged]) == "partial/2094-3"
    assert kept_work([NOTE]) == "devorg/2094-cut-a-coupling"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_the_evidence_names_each_criterion_test_that_is_on_main(tmp_path: Path) -> None:
    origin, work = tmp_path / "origin", tmp_path / "work"
    (origin / "tests").mkdir(parents=True)
    (origin / "tests" / "test_a.py").write_text("def test_one():\n    pass\n")
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "add", ".")
    _git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "a")
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    issue = BoardIssue(external_id="GH-2094", title="t", body=BODY)
    assert BoardStopped(lambda: _Board([]), work).evidence(issue) == (
        "`tests/test_a.py::test_one` is on main",
        "",
    )
