"""The pull request body is written again at every push and when line 2 changes (GIT-R17, issue #6788).

A body written once goes stale: its closing line and its ticks stop matching
the branch. These tests run two pushes on one branch, change only the line
that says what the pull request needs from the operator, and push a record
that says nothing new.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any, cast

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.delivery.steps.delivery import DeliveryRunner, make_policy
from dev_org.core.delivery.steps.delivery.pr_body import rewrite_body, rewrite_need

BODY = (
    "Status: checks failed.\n"
    "Needs you: nothing. The checks here failed; the change is not ready.\n"
    "Written by dev-org on 2 Jan at 10:00 CET, after the local checks failed.\n"
    "\n"
    "## Intent\n"
    "Improve the docs.\n"
    "\n"
    "Part of #6788, which stays open."
)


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
    (work / "docs").mkdir()
    (work / "docs" / "README.md").write_text("Docs root.\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "main")
    return work


class _Gateway:
    """A gateway double: one PR per branch, whose body it reads back and whose edits it counts."""

    def __init__(self, bodies: dict[str, str] | None = None) -> None:
        """Start with the given bodies, one open PR each."""
        self.prs: dict[str, str] = {}
        self.bodies: dict[str, str] = dict(bodies or {})
        self.edits: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """The board's fields are not under test here."""
        del external_id, fields

    def publish_branch(self, *, base: str, branch: str, commit_message: str) -> str:
        """The branch was pushed by the delivery's own git; name it."""
        del base, commit_message
        return branch

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Open one PR per branch; a second call returns the same PR and keeps its body."""
        del fields
        if branch not in self.prs:
            self.prs[branch] = f"PR-{len(self.prs) + 1}"
            self.bodies[self.prs[branch]] = body
        return self.prs[branch]

    def find_pr(self, *, branch: str) -> str | None:
        """The open PR on a branch, or None."""
        return self.prs.get(branch)

    def pr_head(self, *, pr: str) -> dict[str, object]:
        """The PR's state as GitHub shows it, with its body."""
        return {"state": "open", "draft": True, "body": self.bodies.get(pr, "")}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace a PR's body and count the edit."""
        self.edits.append(pr)
        self.bodies[pr] = body


class _StepEngine:
    """A stand-in engine that adds one commit per attempt."""

    def __init__(self) -> None:
        """Start with no attempts."""
        self.steps = 0

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the next step."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        self.steps += 1
        (where / "docs" / f"step-{self.steps}.md").write_text(f"Step {self.steps}.\n")
        _git(where, "add", ".")
        _git(where, "commit", "-m", f"docs: Add step {self.steps} of the docs")
        return _git(where, "rev-parse", "HEAD").strip()


def _failing_check(tmp_path: pathlib.Path, test_name: str) -> str:
    """A local check command that prints a pytest failure line and fails."""
    script = tmp_path / f"check-{test_name}.sh"
    script.write_text(f"#!/bin/sh\necho 'FAILED tests/test_docs.py::{test_name} - AssertionError'\nexit 1\n")
    script.chmod(0o755)
    return str(script)


def test_a_second_push_rewrites_the_body(tmp_path: pathlib.Path) -> None:
    """AC1: the second push's body replaces the first one's, through the gateway the loop uses."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    service = GatewayService(board=cast("Any", gateway), git=cast("Any", gateway), policy=make_policy())
    engine = _StepEngine()

    def runner(check: str) -> DeliveryRunner:
        return DeliveryRunner(
            workspace=work,
            gateway=service,
            engine=cast("Any", engine),
            engine_budget_s=60,
            verify_commands=(check,),
            worktrees_root=tmp_path / "trees",
        )

    first = runner(_failing_check(tmp_path, "test_first")).deliver(external_id="GH-6788")
    pr = str(first["pr"])
    assert "test_first" in gateway.bodies[pr]
    edits_before = len(gateway.edits)

    second = runner(_failing_check(tmp_path, "test_second")).deliver(external_id="GH-6788")

    assert second["pr"] == pr
    body = gateway.bodies[pr]
    assert "test_second" in body
    assert "test_first" not in body
    assert str(second["verified_head"])[:7] in body
    assert gateway.edits[edits_before:] == [pr]  # the second push wrote the body once


def test_a_changed_need_line_rewrites_the_body() -> None:
    """AC2: a new line 2 alone is written over the body, with no push and the rest kept."""
    gateway = _Gateway({"PR-1": BODY})
    need = "Needs you: stopped by you at 10:05 CET. To go on: dev-org deliver 6788."

    assert rewrite_need(gateway, pr="PR-1", need=need)

    lines = gateway.bodies["PR-1"].split("\n")
    assert lines[1] == need
    assert lines[:1] + lines[2:] == BODY.split("\n")[:1] + BODY.split("\n")[2:]
    assert gateway.edits == ["PR-1"]


def test_an_unchanged_record_leaves_the_body_alone() -> None:
    """AC3: a push whose record says the same, only written later, edits nothing."""
    gateway = _Gateway({"PR-1": BODY})
    later = BODY.replace("at 10:00 CET", "at 11:30 CET")

    assert not rewrite_body(gateway, pr="PR-1", body=later)
    assert not rewrite_need(gateway, pr="PR-1", need=BODY.split("\n")[1])

    assert gateway.bodies["PR-1"] == BODY
    assert gateway.edits == []
