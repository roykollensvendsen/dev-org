"""A pull request says when its issue's criteria changed after the attempt started (issue #5816).

BOARD-R42: the attempt goes on with the words it started with, but the body
reads the criteria from the issue as it is written, and ``## Acceptance
criteria`` opens with ``The issue's criteria changed at <HH:MM>, after attempt
<a> started.`` when they changed (GIT-R13). These tests run the real runner
with an engine that edits the issue while it works, and read the body.
"""

from __future__ import annotations

import pathlib
import subprocess
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, cast

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.criteria_change import NOT_COMPARED, changed_note
from dev_org.core.delivery.steps.delivery.pr_body import PrFacts
from dev_org.core.delivery.steps.delivery.tests.test_pr_body_refused import OUTCOMES, VERIFICATION, _Writer

STARTED = (
    "## Why\n\nThe docs are thin.\n\n"
    "## Acceptance criteria\n\n- [ ] 1. The docs name the command\n- [ ] 2. The docs show an example\n"
)
#: The criteria reworded while the attempt runs.
REWORDED = STARTED.replace("show an example", "show two examples")
#: A new sentence under Why and a ticked box: the criteria's words are as they were.
SAME_WORDS = STARTED.replace("thin.", "thin. Readers ask.").replace("- [ ] 1.", "- [x] 1.")

#: 13.05 in Oslo, the issue's last edit as GitHub reports it.
EDITED_AT = "2026-12-29T12:05:00Z"
LINE = "The issue's criteria changed at 13:05, after attempt 1 started."


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in a folder and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A working copy with one commit on main and a bare origin."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    (work / "README.md").write_text("Root.\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "main")
    return work


class _Gateway:
    """A gateway double whose issue text can change, and which keeps the bodies it is given."""

    def __init__(self) -> None:
        """Start with the issue as the attempt finds it, readable, and no pull request."""
        self.issue: dict[str, object] = {"title": "Improve the docs", "body": STARTED, "revision": ""}
        self.readable = True
        self.bodies: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields, or an error once the issue cannot be read."""
        if not self.readable:
            message = "the board did not answer"
            raise RuntimeError(message)
        return {"external_id": external_id, **self.issue}

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Keep the body and open the one pull request."""
        del branch, fields
        self.bodies.append(body)
        return "PR-1"

    def find_pr(self, *, branch: str) -> str | None:
        """No pull request is open before this one."""
        del branch
        return None

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Keep the latest body."""
        del pr
        self.bodies.append(body)


class _EditingEngine:
    """A stand-in engine that commits one change, while someone does ``edit`` to the issue."""

    def __init__(self, edit: Any) -> None:
        """Remember the edit to make midway."""
        self.edit = edit

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Edit the issue, then commit one change."""
        del task, attempt, mandate, budget
        self.edit()
        where = pathlib.Path(workspace)
        (where / "docs.md").write_text("Docs.\n")
        _git(where, "add", ".")
        _git(where, "commit", "-m", "docs: Add a page of docs")
        return _git(where, "rev-parse", "HEAD").strip()


def _criteria_part(body: str) -> list[str]:
    """The lines of the body's ``## Acceptance criteria`` part, heading first."""
    lines = body.splitlines()
    start = lines.index("## Acceptance criteria")
    end = next(n for n in range(start + 1, len(lines)) if lines[n].startswith("## "))
    return lines[start:end]


def _deliver(tmp_path: pathlib.Path, edit: Any) -> str:
    """Run one delivery whose issue ``edit`` changes midway, and return the last body."""
    gateway = _Gateway()
    runner = DeliveryRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", gateway),
        engine=cast("Any", _EditingEngine(lambda: edit(gateway))),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
    )
    with suppress(DeliveryError):  # the double gateway may stop the run after the PR opens
        runner.deliver(external_id="GH-5816")
    assert gateway.bodies, "the delivery opened no pull request"
    return gateway.bodies[-1]


def _reword(gateway: _Gateway) -> None:
    gateway.issue = {**gateway.issue, "body": REWORDED, "revision": EDITED_AT}


def _same_words(gateway: _Gateway) -> None:
    gateway.issue = {**gateway.issue, "body": SAME_WORDS, "revision": EDITED_AT}


def _unreadable(gateway: _Gateway) -> None:
    gateway.readable = False


def test_a_delivery_whose_criteria_change_midway_says_so(tmp_path: pathlib.Path) -> None:
    """AC1: the criteria part opens with the changed line, its time in Oslo and the attempt."""
    part = _criteria_part(_deliver(tmp_path, _reword))

    assert part[1] == LINE


def test_an_edit_that_keeps_the_criteria_adds_no_line(tmp_path: pathlib.Path) -> None:
    """AC2: a new sentence under Why and a ticked box leave the criteria part without the line."""
    body = _deliver(tmp_path, _same_words)

    assert "criteria changed" not in body
    assert NOT_COMPARED not in body
    assert changed_note(STARTED, {"body": SAME_WORDS, "revision": EDITED_AT}, attempt=1, now=_NOW) == ""
    assert changed_note(STARTED, {"body": REWORDED, "revision": EDITED_AT}, attempt=2, now=_NOW) == (
        "The issue's criteria changed at 13:05, after attempt 2 started."
    )


def test_an_issue_that_cannot_be_read_again_still_opens_its_pull_request(tmp_path: pathlib.Path) -> None:
    """AC3: the pull request opens, and its criteria part says they could not be compared."""
    part = _criteria_part(_deliver(tmp_path, _unreadable))

    assert part[1] == NOT_COMPARED


class _NoteWriter(_Writer):
    """The body writer run in this repository, so its pr-body check is the real one."""

    def written(self, facts: PrFacts) -> str:
        """The body dev-org writes from ``facts``, with no engine report."""
        return self._pr_body(facts, report=None, budget_s=600)


@pytest.mark.parametrize("note", [LINE, NOT_COMPARED])
def test_the_body_with_either_line_passes_the_real_pr_body_check(note: str) -> None:
    """The opening line keeps the body inside this repository's own pr-body check (GIT-R13)."""
    writer = _NoteWriter()
    facts = PrFacts(
        external_id="GH-5816",
        branch="deliver/GH-5816",
        title="The cart shows its total",
        verification=VERIFICATION,
        verified_head="abc1234",
        outcome=OUTCOMES["all-checked"],
        criteria_note=note,
    )
    body = writer.written(facts)

    assert _criteria_part(body)[1] == note
    assert writer.faults(body) == []


_NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
