"""The runner's own evidence step reads a test on main that the local run skipped (issue #4334).

This replays issue #291's shape: the named PostgreSQL test stands on main,
the branch leaves it unchanged, and this machine's run left no result for
it. The step the runner calls must say skipped, never not found.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.attempt_steps import AttemptStepsMixin
from dev_org.core.delivery.steps.delivery.engine_report import EngineReport

if TYPE_CHECKING:
    from pathlib import Path

_ISSUE = """## Why

The store keeps its rows in PostgreSQL.

## Acceptance criteria

- [ ] 1. A row written to the store is read back.
"""

_JUNIT = (
    '<testsuites><testsuite name="pytest">'
    '<testcase classname="tests.test_other" name="test_other"/>'
    "</testsuite></testsuites>"
)
_ON_MAIN = "def test_a_row_is_read_back():\n    assert True\n"
_ELSE = "def test_other():\n    pass\n"


class _Runner(AttemptStepsMixin):
    """Just enough of the delivery runner to call its evidence step on a real working tree."""

    def __init__(self, work: Path) -> None:
        self.work = work

    def _git(self, *args: str) -> str:
        return _run_git(self.work, *args)

    def evidence_line(self) -> str:
        """The one evidence line the runner's own step writes for criterion 1."""
        (evidence,) = self._criterion_evidence(
            {"body": _ISSUE},
            branch="devorg/291",
            report=EngineReport(criteria={"1": "tests/test_store_pg.py::test_a_row_is_read_back"}),
            verification={"results": [{"passed": True}]},
        )
        return evidence.evidence

    def _active_dir(self) -> Path:
        return self.work


def _run_git(work: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=work, check=True, capture_output=True, text=True).stdout


def _repo(tmp_path: Path, test_file: str) -> _Runner:
    _run_git(tmp_path, "init", "-q", "-b", "main")
    _run_git(tmp_path, "config", "user.email", "t@example.invalid")
    _run_git(tmp_path, "config", "user.name", "t")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_store_pg.py").write_text(test_file, encoding="utf-8")
    _run_git(tmp_path, "add", "tests")
    _run_git(tmp_path, "commit", "-q", "-m", "test: start")
    _run_git(tmp_path, "checkout", "-q", "-b", "devorg/291")
    (tmp_path / "README.md").write_text("unrelated\n", encoding="utf-8")
    _run_git(tmp_path, "add", "README.md")
    _run_git(tmp_path, "commit", "-q", "-m", "docs: unrelated change")
    (tmp_path / ".devorg").mkdir()
    (tmp_path / ".devorg" / "junit.xml").write_text(_JUNIT, encoding="utf-8")
    return _Runner(tmp_path)


def test_the_runner_reads_an_unreported_test_on_main_as_skipped(tmp_path: Path) -> None:
    line = _repo(tmp_path, _ON_MAIN).evidence_line()
    assert "`test_a_row_is_read_back` was skipped:" in line
    assert "was not found" not in line


def test_the_runner_still_finds_a_missing_test_not_found(tmp_path: Path) -> None:
    assert _repo(tmp_path, _ELSE).evidence_line() == "Not met: `test_a_row_is_read_back` was not found."
