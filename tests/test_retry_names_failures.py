"""A retry is told which checks failed last time (issue #944).

An attempt that continued a failed draft knew nothing of why it failed. These
tests run two attempts with a stand-in engine: the first fails a check, the
second is told that check and its first error line, fixes it, and its draft
is taken out of draft so it merges like any other pull request.
"""

from __future__ import annotations

import pathlib
import subprocess
from typing import Any, cast

from dev_org.core import retry_failures
from dev_org.core.delivery import DeliveryRunner

#: A check that fails, pytest-style, until the second step of the docs exists.
CHECK = (
    "test -f docs/step-2.md || "
    "{ echo 'FAILED tests/test_docs.py::test_step_two - AssertionError: step 2 is missing'; exit 1; }"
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
    """A gateway double: one PR per branch that remembers its draft state."""

    def __init__(self) -> None:
        """Start with no PRs."""
        self.prs: dict[str, str] = {}
        self.draft: dict[str, bool] = {}
        self.labels_removed: list[str] = []
        self.released: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields."""
        return {"external_id": external_id, "title": "Improve the docs", "body": "Improve the docs."}

    def open_pr(self, *, branch: str, draft: bool, **fields: object) -> str:
        """Open one PR per branch; a second call returns the same PR, draft state unchanged."""
        del fields
        if branch not in self.prs:
            self.prs[branch] = f"PR-{len(self.prs) + 1}"
            self.draft[self.prs[branch]] = draft
        return self.prs[branch]

    def find_pr(self, *, branch: str) -> str | None:
        """The open PR on a branch, or None."""
        return self.prs.get(branch)

    def mark_pr_ready(self, pr: str) -> None:
        """Take the PR out of draft."""
        self.draft[pr] = False

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Record the labels taken off."""
        del labels
        self.labels_removed.append(pr)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Record a release; this test expects none."""
        del branch, head_sha, issue
        self.released.append(pr)
        return f"partial/{pr}"


class _StepEngine:
    """A stand-in engine that records its prompt and adds one commit per attempt."""

    def __init__(self) -> None:
        """Start with no recorded prompts."""
        self.mandates: list[str] = []

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Record the prompt, then commit the next step of the docs."""
        del task, attempt, budget
        self.mandates.append(mandate)
        where = pathlib.Path(workspace)
        step = len(self.mandates)
        (where / "docs" / f"step-{step}.md").write_text(f"Step {step}.\n")
        _git(where, "add", ".")
        _git(where, "commit", "-m", f"docs: Add step {step} of the docs")
        return _git(where, "rev-parse", "HEAD").strip()


def test_a_retry_is_told_what_failed_and_its_passing_draft_is_made_ready(tmp_path: pathlib.Path) -> None:
    """AC1 and AC2: the retry's prompt names the failure; once its checks pass the draft is ready."""
    work = _repo(tmp_path)
    gateway = _Gateway()
    engine = _StepEngine()

    def runner() -> DeliveryRunner:
        return DeliveryRunner(
            workspace=work,
            gateway=cast("Any", gateway),
            engine=cast("Any", engine),
            engine_budget_s=60,
            verify_commands=(CHECK,),
            worktrees_root=tmp_path / "trees",
        )

    first = runner().deliver(external_id="GH-944")
    assert first["draft"] is True
    assert first["outcome"] == "failed"
    pr = str(first["pr"])
    assert gateway.draft[pr] is True
    assert "What failed last time" not in engine.mandates[0]  # a new start is told nothing

    second = runner().deliver(external_id="GH-944")
    retry_prompt = engine.mandates[1]
    assert "What failed last time" in retry_prompt
    assert "Fix these first" in retry_prompt
    assert CHECK in retry_prompt  # the check that failed
    assert "tests/test_docs.py::test_step_two" in retry_prompt  # the test that failed
    assert "AssertionError: step 2 is missing" in retry_prompt  # with its first error line

    assert second["pr"] == pr
    assert second["draft"] is False
    assert second["complete"] is True
    assert gateway.draft[pr] is False  # marked ready for review, so it merges like any other
    assert gateway.labels_removed == [pr]
    assert gateway.released == []
    branch = str(second["branch"])
    assert retry_failures.load(lambda *a: _git(work, *a), branch) == []  # the record is cleared


def test_the_first_error_line_is_the_first_that_reads_like_an_error() -> None:
    """AC1: a check's first error line is picked from its output, not its first line."""
    verification: dict[str, object] = {
        "results": [
            {"command": "ruff check", "passed": True, "tail": ["All checks passed!"]},
            {
                "command": "mypy src",
                "passed": False,
                "tail": ["Checking...", "src/a.py:3: error: bad type", "x"],
            },
        ]
    }

    found = retry_failures.failures(verification)

    assert found == [{"kind": "check", "name": "mypy src", "error": "src/a.py:3: error: bad type"}]
    assert "mypy src" in retry_failures.prompt(found)
    assert retry_failures.prompt([]) == ""


def test_a_retry_brief_names_at_most_three_failing_tests() -> None:
    """DEL-R40: a later attempt's brief names at most three failing tests, and counts the rest."""
    found = [{"kind": "check", "name": "uv run pytest", "error": "5 failed"}]
    found += [
        {"kind": "test", "name": f"tests/test_x.py::test_{n}", "error": "AssertionError"} for n in range(5)
    ]

    text = retry_failures.prompt(found)

    assert "check `uv run pytest`" in text
    assert [n for n in range(5) if f"test_{n}`" in text] == [0, 1, 2]
    assert "and 2 more failing tests" in text


def test_a_retry_brief_with_few_failing_tests_names_them_all() -> None:
    """Three or fewer failing tests are all named, with no count of more."""
    found = [{"kind": "test", "name": f"tests/test_x.py::test_{n}", "error": "boom"} for n in range(3)]

    text = retry_failures.prompt(found)

    assert all(f"test_{n}`" in text for n in range(3))
    assert "more failing tests" not in text
