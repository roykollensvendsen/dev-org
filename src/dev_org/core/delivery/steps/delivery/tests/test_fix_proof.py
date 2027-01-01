"""A bug fix shows whether its new test fails without the fix (issue #4482).

Each test makes a small repository with a real bug on main and a branch that
mends it, and lets pytest run in it, so the answers come from real test runs.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import time
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.core.delivery.steps.delivery import VERIFY_BUDGET_S, DeliveryRunner, fix_proof
from dev_org.core.delivery.steps.delivery.checks import run_check
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
    _git,
    _git_out,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
OLD_TEST = "from calc import add\n\n\ndef test_zero():\n    assert add(3, 0) == 3\n"

TELLS = OLD_TEST + "\n\ndef test_sum():\n    assert add(1, 2) == 3\n"
TELLS_NOTHING = OLD_TEST + "\n\ndef test_sum():\n    assert add(5, 0) == 5\n"
NEEDS_NEW_NAME = "from calc import add, double\n\n\ndef test_double():\n    assert double(add(1, 1)) == 4\n"
WITH_DOUBLE = FIXED + "\n\ndef double(a):\n    return 2 * a\n"
MISSING_ATTRIBUTE = "import calc\n\n\ndef test_double():\n    assert calc.double(2) == 4\n"
FAILS_OUTSIDE_THE_CHECKOUT = (
    "import pathlib\n\n\ndef test_place():\n"
    "    assert (pathlib.Path(__file__).resolve().parents[5] / '.git').exists()\n"
)

FAILED_LINE = "- The fix's new tests fail on the code before the fix, as they should."
PASSED_LINE = "- The fix's new tests pass also without the fix, so they do not prove it."
UNKNOWN_START = "- Could not tell whether the fix's new tests fail without the fix: "


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A repository whose main holds the bug and a test that does not see it."""
    folder = tmp_path / "repo"
    (folder / "src").mkdir(parents=True)
    (folder / "tests").mkdir()
    (folder / "src" / "calc.py").write_text(BUGGY)
    (folder / "tests" / "test_calc.py").write_text(OLD_TEST)
    (folder / ".gitignore").write_text("__pycache__/\n.devorg*\nsrc/built.py\n")
    _git(folder, "init", "-b", "main")
    _git(folder, "config", "user.email", "test@dev-org.local")
    _git(folder, "config", "user.name", "dev-org test")
    _git(folder, "add", ".")
    _git(folder, "commit", "-m", "init")
    return folder


class FixingEngine:
    """An engine double that commits the given source and test as one change."""

    def __init__(self, source: str, test: str, subject: str) -> None:
        """Keep what the change writes and the commit's subject."""
        self.source, self.test, self.subject = source, test, subject

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Write the change and commit it, once."""
        del task, attempt, mandate, budget
        where = pathlib.Path(workspace)
        _change(where, self.source, self.test, self.subject)
        return _git_out(where, "rev-parse", "HEAD").strip()

    def session_usage(self) -> None:
        """Report no usage."""


def _change(
    where: pathlib.Path, source: str, test: str, subject: str = "fix: Add instead of subtracting"
) -> None:
    (where / "src" / "calc.py").write_text(source)
    (where / "tests" / "test_calc.py").write_text(test)
    _git(where, "add", "src/calc.py", "tests/test_calc.py")
    _git(where, "commit", "-m", subject)


def _deliver(
    repo: pathlib.Path, source: str, test: str, subject: str = "fix: Add instead of subtracting"
) -> tuple[str, list[Any]]:
    """Run one whole delivery; the pull request's body and the proof's trace payloads."""
    git = FakeGit()
    records: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=repo,
        gateway=FakeGateway(board=FakeBoard(title="Sums come out wrong"), git=git),
        engine=FixingEngine(source, test, subject),
        engine_budget_s=600,
        verify_commands=(),
        verify_budget_s=VERIFY_BUDGET_S,
        event_sink=records.append,
    )
    runner.deliver(external_id="GH-77")
    proofs = [record["payload"] for record in records if record["event_type"] == fix_proof.FIX_PROOF_EVENT]
    return next(iter(git.bodies.values())), proofs


def _ground(repo: pathlib.Path, **changes: object) -> fix_proof.Ground:
    """The proof's ground in ``repo``, with the plain check runner."""

    def git(*args: str) -> str:
        return _git_out(repo, *args)

    def env(tmpdir: pathlib.Path) -> dict[str, str]:
        return {**os.environ, "TMPDIR": str(tmpdir)}

    given: dict[str, object] = {"git": git, "runner": run_check, "env": env, "workspace": repo}
    return fix_proof.Ground(**{**given, **changes})  # type: ignore[arg-type]


def _branch(repo: pathlib.Path, source: str, test: str) -> str:
    _git(repo, "checkout", "-b", "work")
    _change(repo, source, test)
    return "work"


def test_a_test_that_sees_the_bug_failed_as_it_should(repo: pathlib.Path) -> None:
    body, proofs = _deliver(repo, FIXED, TELLS)

    assert body.count(FAILED_LINE) == 1
    assert [proof["answer"] for proof in proofs] == [fix_proof.FAILED]
    assert proofs[0]["tests"] == ["tests/test_calc.py::test_sum"]  # the untouched test is left out


def test_a_test_that_misses_the_bug_passed_also_without_the_fix(repo: pathlib.Path) -> None:
    body, proofs = _deliver(repo, FIXED, TELLS_NOTHING)

    assert body.count(PASSED_LINE) == 1
    assert [proof["answer"] for proof in proofs] == [fix_proof.PASSED]
    assert "Status: complete" in body or "Status: criteria not checked" in body  # the answer stops nothing


@pytest.mark.parametrize("test", [NEEDS_NEW_NAME, MISSING_ATTRIBUTE])
def test_an_import_error_or_a_missing_name_could_not_tell(repo: pathlib.Path, test: str) -> None:
    body, proofs = _deliver(repo, WITH_DOUBLE, test)

    assert body.count(UNKNOWN_START + "they stopped on an import error or a missing name.") == 1
    assert [proof["answer"] for proof in proofs] == [fix_proof.UNKNOWN]


@pytest.mark.parametrize(
    ("source", "test", "answer"),
    [
        (FIXED, TELLS, fix_proof.FAILED),
        (FIXED, TELLS_NOTHING, fix_proof.PASSED),
        (WITH_DOUBLE, NEEDS_NEW_NAME, fix_proof.UNKNOWN),
    ],
)
def test_a_small_repository_gives_each_of_the_three_answers(
    repo: pathlib.Path, source: str, test: str, answer: str
) -> None:
    branch = _branch(repo, source, test)

    assert fix_proof.prove(_ground(repo), branch).answer == answer
    assert not _git_out(repo, "status", "--porcelain").strip()  # the working copy is untouched


def test_the_pull_request_and_the_trace_carry_one_answer_that_stops_nothing(repo: pathlib.Path) -> None:
    body, proofs = _deliver(repo, FIXED, TELLS_NOTHING)

    checked = body.split("## How it was checked")[1].split("\n## ")[0]
    assert checked.count(PASSED_LINE) == 1
    assert len(proofs) == 1
    assert proofs[0]["answer"] == fix_proof.PASSED


def test_a_change_that_is_no_fix_gets_no_answer(repo: pathlib.Path) -> None:
    body, proofs = _deliver(repo, FIXED, TELLS, "feat: Add numbers")

    assert not proofs
    assert "without the fix" not in body
    assert "before the fix" not in body


def test_a_late_run_could_not_tell(repo: pathlib.Path) -> None:
    limits: list[float | None] = []

    def slow(
        command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env
        limits.append(timeout)
        raise subprocess.TimeoutExpired(command, timeout or 0)

    branch = _branch(repo, FIXED, TELLS)
    ends_at = time.monotonic() + 30

    proof = fix_proof.prove(_ground(repo, runner=slow, ends_at=ends_at), branch)

    assert proof == fix_proof.Proof(fix_proof.UNKNOWN, "the run did not finish in time")
    assert limits[0] is not None
    assert 0 < limits[0] <= 30  # never past the delivery's own time


def test_a_broken_run_could_not_tell(repo: pathlib.Path) -> None:
    def broken(
        command: str, *, cwd: pathlib.Path, env: Mapping[str, str], timeout: float | None
    ) -> subprocess.CompletedProcess[str]:
        del cwd, env, timeout
        raise FileNotFoundError(2, "no such tool", command)

    branch = _branch(repo, FIXED, TELLS)

    assert fix_proof.prove(_ground(repo, runner=broken), branch).answer == fix_proof.UNKNOWN


def test_a_git_that_fails_could_not_tell(repo: pathlib.Path) -> None:
    def git(*args: str) -> str:
        raise DeliveryError(" ".join(args))

    assert fix_proof.prove(_ground(repo, git=git), "work").answer == fix_proof.UNKNOWN


def test_a_test_that_fails_for_its_folder_is_no_proof(repo: pathlib.Path) -> None:
    branch = _branch(repo, FIXED, FAILS_OUTSIDE_THE_CHECKOUT)

    proof = fix_proof.prove(_ground(repo), branch)

    assert proof.answer == fix_proof.UNKNOWN
    assert "also fail with the fix" in proof.reason


def test_a_file_the_build_made_does_not_hide_the_answer(repo: pathlib.Path) -> None:
    (repo / "src" / "built.py").write_text("VERSION = 1\n")  # git ignores it, as a version file
    branch = _branch(repo, "import built\n\n\n" + FIXED, "import built\n" + TELLS)

    assert fix_proof.prove(_ground(repo), branch).answer == fix_proof.FAILED


def test_a_new_value_on_an_old_test_counts_as_changed(repo: pathlib.Path) -> None:
    head = "import pytest\nfrom calc import add\n\n\n"
    body = "def test_add(b):\n    assert add(0, b) == b\n"
    (repo / "tests" / "test_calc.py").write_text(f'{head}@pytest.mark.parametrize("b", [0])\n{body}')
    _git(repo, "commit", "-am", "test: Take the value as an argument")
    branch = _branch(repo, FIXED, f'{head}@pytest.mark.parametrize("b", [0, 4])\n{body}')

    proof = fix_proof.prove(_ground(repo), branch)

    assert proof == fix_proof.Proof(fix_proof.FAILED, tests=("tests/test_calc.py::test_add",))


@pytest.mark.parametrize(
    ("title", "expected"),
    [("fix: A", True), ("fix(tui)!: A", True), ("feat: A", False), ("fixture: A", False)],
)
def test_only_a_fix_title_is_a_fix(title: str, *, expected: bool) -> None:
    assert fix_proof.is_fix(title) is expected
