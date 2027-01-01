"""A kept draft's body and trace show its latest failure (issue #1117).

On 16 December a draft went through five more attempts while its body still
showed the first attempt's failure. These tests run two failed attempts on
the same draft and read the body and the ``delivery.ended`` record.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any, cast

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.merge.drafts import draft_body
from dev_org.model.board.lifecycle import CriterionEvidence, attempt_outcome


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
    """A gateway double: one PR per branch, whose body the first open sets and edits replace."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.bodies: dict[str, str] = {}

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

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

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace a PR's body."""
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


def test_a_second_failed_attempt_replaces_the_first_ones_body(tmp_path: pathlib.Path) -> None:
    """AC1: the kept draft's body carries the second attempt's commit and failing test."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()

    def runner(check: str) -> DeliveryRunner:
        return DeliveryRunner(
            workspace=work,
            gateway=cast("Any", gateway),
            engine=cast("Any", engine),
            engine_budget_s=60,
            verify_commands=(check,),
            worktrees_root=tmp_path / "trees",
        )

    first = runner(_failing_check(tmp_path, "test_first")).deliver(external_id="GH-1117")
    pr = str(first["pr"])
    assert "test_first" in gateway.bodies[pr]

    second = runner(_failing_check(tmp_path, "test_second")).deliver(external_id="GH-1117")
    assert second["pr"] == pr
    body = gateway.bodies[pr]
    assert "test_second" in body
    assert "test_first" not in body
    assert str(second["verified_head"])[:7] in body
    assert "Written by dev-org on" in body


def test_delivery_ended_for_a_kept_draft_names_the_failing_tests(tmp_path: pathlib.Path) -> None:
    """AC2: ``delivery.ended`` for a kept draft names its failing tests."""
    work = _repo(tmp_path)
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=work,
        gateway=cast("Any", _Gateway()),
        engine=cast("Any", _StepEngine()),
        engine_budget_s=60,
        verify_commands=(_failing_check(tmp_path, "test_named"),),
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    )

    runner.deliver(external_id="GH-1117")

    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    payload = cast("dict[str, object]", ended[-1]["payload"])
    assert payload["draft_kept"] is True
    assert payload["failing_tests"] == ["tests/test_docs.py::test_named"]


def test_failing_tests_are_capped_at_ten() -> None:
    """AC2: a broken suite names at most ten failing tests."""
    tail = [f"FAILED tests/test_x.py::test_{n} - boom" for n in range(15)]
    verification: dict[str, object] = {"results": [{"command": "check", "passed": False, "tail": tail}]}

    assert len(draft_body.failing_tests(verification)) == draft_body.MOST_TESTS


def test_an_unchecked_criterion_is_named_with_its_reason() -> None:
    """AC3: checks passed but a criterion was not checked; the record names it and why."""
    evidence = (
        CriterionEvidence(n=1, text="One", evidence="Checked: test_one passed."),
        CriterionEvidence(n=2, text="Two", evidence="Not checked: no test named for this criterion."),
    )
    outcome = attempt_outcome(evidence=evidence, checks_failed=False)
    verification: dict[str, object] = {"results": [{"command": "check", "passed": True, "tail": []}]}

    facts = draft_body.ended_facts(verification, outcome)

    assert outcome.draft
    assert facts["failing_tests"] == []
    assert facts["unchecked_criteria"] == [
        {"criterion": 2, "why": "Not checked: no test named for this criterion."}
    ]
