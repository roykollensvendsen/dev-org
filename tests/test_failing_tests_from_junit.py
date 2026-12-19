"""A failed check names its failing tests from the checks' JUnit file (issue #1175).

On 16 and 17 December most drafts ended with ``failing_tests: []``: the
printed summary held only pytest's count, so no line named a test. These
tests run a delivery whose check prints a count-only summary and leaves a
stand-in ``.devorg/junit.xml``, then read ``delivery.ended`` and the retry's
brief.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any, cast

import pytest

from dev_org.core import checks_handback, draft_body, junit_results, retry_failures
from dev_org.core.delivery import DeliveryRunner

_JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="1" tests="3">
<testcase classname="tests.test_docs" name="test_passes" time="0.1"/>
<testcase classname="tests.test_docs" name="test_broken" time="0.1">
<failure message="AssertionError: assert 1 == 2">long trace</failure></testcase>
<testcase classname="tests.test_docs.TestSetup" name="test_fixture" time="0.1">
<error message="fixture 'db' not found">trace</error></testcase>
</testsuite></testsuites>
"""
_NAMES = ["tests/test_docs.py::test_broken", "tests/test_docs.py::TestSetup::test_fixture"]
#: One gateway per working copy, so a second attempt finds the first one's draft.
_GATEWAYS: dict[str, object] = {}


@pytest.fixture(autouse=True)
def _no_fix_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """These deliveries end after one engine turn, as the tests were written for.

    Without git's 10-second pause (#1959) a 60-second budget leaves room for
    the extra turn that hands red checks back to the engine; that turn has its
    own tests, and here it would only shift which brief is the retry's.
    """
    monkeypatch.setattr(checks_handback, "worth_a_turn", lambda **_: False)


def _git(where: pathlib.Path, *args: str) -> str:
    """Run git in a folder and return stdout; a failure is a test error."""
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _repo(tmp_path: pathlib.Path) -> pathlib.Path:
    """A working copy with one commit on main, a bare origin, and ``.devorg/`` ignored."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    work = tmp_path / "work"
    work.mkdir()
    _git(work, "init", "-b", "main")
    _git(work, "config", "user.email", "test@dev-org.local")
    _git(work, "config", "user.name", "dev-org test")
    (work / "docs").mkdir()
    (work / "docs" / "README.md").write_text("Docs root.\n")
    (work / ".gitignore").write_text(".devorg/\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "init")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-u", "origin", "main")
    return work


class _Gateway:
    """A gateway double: one PR per branch, whose body edits replace."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Open one PR per branch; a second call returns the same PR."""
        del body, fields
        return self.prs.setdefault(branch, f"PR-{len(self.prs) + 1}")

    def find_pr(self, *, branch: str) -> str | None:
        """The open PR on a branch, or None."""
        return self.prs.get(branch)

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Accept a body edit."""
        del pr, body


class _StepEngine:
    """A stand-in engine that adds one commit per attempt and keeps each mandate."""

    def __init__(self) -> None:
        """Start with no attempts."""
        self.mandates: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the next step."""
        del task, attempt, budget
        self.mandates.append(mandate)
        where = pathlib.Path(workspace)
        (where / "docs" / f"step-{len(self.mandates)}.md").write_text("Step.\n")
        _git(where, "add", "docs")
        _git(where, "commit", "-m", f"docs: Add step {len(self.mandates)} of the docs")
        return _git(where, "rev-parse", "HEAD").strip()


def _check(tmp_path: pathlib.Path, *, junit: bool) -> str:
    """A failing check that prints only pytest's count, and may leave a JUnit file."""
    script = tmp_path / f"check-{junit}.sh"
    write = f"mkdir -p .devorg\ncat > .devorg/junit.xml <<'EOF'\n{_JUNIT}EOF\n" if junit else ""
    script.write_text(f"#!/bin/sh\n{write}echo '1 failed, 1 error, 1 passed in 0.30s'\nexit 1\n")
    script.chmod(0o755)
    return str(script)


def _run(tmp_path: pathlib.Path, work: pathlib.Path, engine: _StepEngine, *, junit: bool) -> dict[str, Any]:
    """Deliver one attempt and return its ``delivery.ended`` payload."""
    events: list[dict[str, object]] = []
    DeliveryRunner(
        workspace=work,
        gateway=cast("Any", _GATEWAYS.setdefault(str(work), _Gateway())),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=(_check(tmp_path, junit=junit),),
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    ).deliver(external_id="GH-1175")
    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    return cast("dict[str, Any]", ended[-1]["payload"])


def test_a_count_only_summary_takes_the_names_from_junit(tmp_path: pathlib.Path) -> None:
    """AC1: with no name in the printed output, ``delivery.ended`` names the JUnit failures."""
    payload = _run(tmp_path, _repo(tmp_path), _StepEngine(), junit=True)

    assert payload["draft_kept"] is True
    assert payload["failing_tests"] == _NAMES
    assert payload["failing_tests_source"] == "junit"


def test_the_retry_brief_lists_the_junit_names(tmp_path: pathlib.Path) -> None:
    """AC2: the attempt that continues the draft is told the tests JUnit named."""
    work = _repo(tmp_path)
    engine = _StepEngine()
    _run(tmp_path, work, engine, junit=True)
    _run(tmp_path, work, engine, junit=True)

    brief = engine.mandates[-1]
    assert "## What failed last time" in brief
    assert "test `tests/test_docs.py::test_broken`: AssertionError: assert 1 == 2" in brief
    assert "test `tests/test_docs.py::TestSetup::test_fixture`: fixture 'db' not found" in brief


def test_no_names_and_no_junit_says_unknown(tmp_path: pathlib.Path) -> None:
    """AC3: neither printed names nor a JUnit file leaves the list empty and the source unknown."""
    payload = _run(tmp_path, _repo(tmp_path), _StepEngine(), junit=False)

    assert payload["failing_tests"] == []
    assert payload["failing_tests_source"] == "unknown"


def test_printed_names_still_win_over_junit() -> None:
    """A name in the printed output is used as before, and its source is ``output``."""
    tail = ["FAILED tests/test_x.py::test_printed - boom"]
    verification: dict[str, object] = {
        "results": [{"command": "check", "passed": False, "tail": tail}],
        junit_results.JUNIT_FAILED: [{"kind": "test", "name": "tests/test_x.py::test_other", "error": "e"}],
    }

    assert draft_body.failing_tests(verification) == ["tests/test_x.py::test_printed"]
    assert retry_failures.test_source(verification) == "output"


def test_an_unreadable_junit_file_is_no_file(tmp_path: pathlib.Path) -> None:
    """A missing or broken JUnit file is None, never an empty list of failures."""
    broken = tmp_path / "junit.xml"
    broken.write_text("<testsuites><testcase")

    assert junit_results.failed_cases(tmp_path / "missing.xml") is None
    assert junit_results.failed_cases(broken) is None
