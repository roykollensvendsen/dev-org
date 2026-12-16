"""A pure move proves itself with existing tests passing unchanged (issue #1086).

A named test counts as evidence only when the branch changed a line inside
it. That is right for new behaviour, but a slice that moves code without
changing behaviour proves itself with tests it must not touch, so on 16
December three such slices became drafts reading "was not found". These
tests pin the rule: a branch of only ``refactor:`` or ``test:`` commits
counts an unchanged passing test; one ``feat:`` or ``fix:`` commit keeps
the old demand that the branch changed the test.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from tests.test_delivery import CriteriaBoard, FakeGateway, FakeGit, _git, _git_out, _junit

from dev_org.core.delivery import DeliveryRunner
from dev_org.core.refactor_evidence import commit_type, is_pure_move

NAMED = "tests/test_evidence.py::test_evidence_passes"


@pytest.fixture
def workspace(tmp_path: pathlib.Path) -> pathlib.Path:
    """A git working copy whose main already holds the passing test."""
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "test@dev-org.local")
    _git(tmp_path, "config", "user.name", "dev-org test")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_evidence.py").write_text(
        "def test_evidence_passes() -> None:\n    assert True\n"
    )
    (tmp_path / "old_home.py").write_text("VALUE = 1\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "init")
    return tmp_path


class MoveEngine:
    """An engine that moves code in the given commits and leaves the test as it was."""

    def __init__(self, subjects: tuple[str, ...]) -> None:
        """Record the commit subjects to make, one commit each."""
        self.subjects = subjects

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Make one commit per subject outside the test, then leave report and JUnit."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        for index, subject in enumerate(self.subjects):
            (where / f"new_home_{index}.py").write_text("VALUE = 1\n", encoding="utf-8")
            _git(where, "add", f"new_home_{index}.py")
            _git(where, "commit", "-m", subject)
        devorg = where / ".devorg"
        devorg.mkdir(exist_ok=True)
        payload = {"schema": "dev-org.engine-report.v1", "criteria": {"1": NAMED}}
        (devorg / "report.json").write_text(json.dumps(payload), encoding="utf-8")
        (devorg / "junit.xml").write_text(_junit("test_evidence_passes", passed=True), encoding="utf-8")
        return _git_out(where, "rev-parse", "HEAD").strip()

    def session_usage(self) -> object | None:
        """Report no usage: the move engine spends nothing."""
        return None


def _deliver(workspace: pathlib.Path, subjects: tuple[str, ...]) -> tuple[dict[str, object], str]:
    """Deliver one issue through a move engine; return the result and the PR body."""
    git = FakeGit()
    board = CriteriaBoard(body="## Acceptance criteria\n- [ ] the evidence test passes\n")
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=board, git=git),
        engine=MoveEngine(subjects),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )
    result = runner.deliver(external_id="GH-77")
    return result, git.bodies[str(result["branch"])]


def test_a_pure_move_counts_an_unchanged_passing_test(workspace: pathlib.Path) -> None:
    """AC1: only refactor and test commits, the named test untouched and passing, is checked."""
    result, body = _deliver(workspace, ("refactor: Move the value to its new home", "test: Tidy a test name"))

    assert result["complete"] is True
    assert "- [x] 1. the evidence test passes" in body
    assert "Checked: `test_evidence_passes` passed." in body


@pytest.mark.parametrize("behaviour", ["feat: Add a value", "fix: Correct the value"])
def test_a_branch_with_new_behaviour_still_needs_the_test_changed(
    workspace: pathlib.Path, behaviour: str
) -> None:
    """AC2: one feat or fix commit keeps the demand that the branch changed the test."""
    result, body = _deliver(workspace, ("refactor: Move the value to its new home", behaviour))

    assert result["complete"] is False
    assert "- [ ] 1. the evidence test passes" in body
    assert "Not met: `test_evidence_passes` was not found." in body


@pytest.mark.parametrize(
    "subjects",
    [["refactor: Move a module", "test: Rename a test"], ["refactor(core): Move a module"]],
)
def test_only_refactor_and_test_commits_make_a_pure_move(subjects: list[str]) -> None:
    """AC1: a branch of only refactor and test commits is a pure move."""
    assert is_pure_move(subjects)


@pytest.mark.parametrize(
    "subjects",
    [
        ["refactor: Move a module", "feat: Add a flag"],
        ["fix: Mend a bug"],
        ["docs: Explain the move"],
        ["refactor!: Break the interface"],
        ["Move a module without a type"],
        [],
    ],
)
def test_any_other_commit_makes_no_pure_move(subjects: list[str]) -> None:
    """AC2: a feat, fix, other or missing type, or no commit at all, is no pure move."""
    assert not is_pure_move(subjects)


def test_the_commit_type_is_read_from_the_subject() -> None:
    """A scoped subject keeps its type; an untyped one has none."""
    assert commit_type("refactor(core): Move it") == "refactor"
    assert commit_type("Move it") is None
