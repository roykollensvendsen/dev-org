"""An issue whose draft waits on CI is not picked again (issue #1322).

On 17 December the loop picked issue #291 three times while its draft PR
#1312 waited on CI; each attempt pushed a new head, so CI never finished.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import retry_failures
from dev_org.core.merge.drafts import ready_on_ci, ready_on_ci_round
from dev_org.model.board.board import BoardIssue, pick

if TYPE_CHECKING:
    import pathlib

    import pytest

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


class FakeGitHub:
    """Answers CI's checks for one head and records the ready pull requests."""

    def __init__(self, checks: dict[str, str]) -> None:
        self.checks = checks
        self.ready: list[str] = []

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return self.checks

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        del pr, body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        self.ready.append(pr)


def _issue(*, has_open_pr: bool = False) -> BoardIssue:
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id="GH-291", title="x", labels=labels, body=_BODY, has_open_pr=has_open_pr)


def _register(tmp_path: pathlib.Path) -> ready_on_ci_round.WaitingDrafts:
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    register.add(
        ready_on_ci.WaitingDraft(
            pr="1312", head="abc", criteria={"1": "tests/t.py::test_one"}, closing_line="Closes #291"
        )
    )
    return register


def test_waiting_draft_issue_is_skipped(tmp_path: pathlib.Path) -> None:
    """AC1: the loop skips the issue with the reason "its draft waits on CI"."""
    register = _register(tmp_path)
    skips: list[tuple[str, str]] = []
    select = ready_on_ci_round.skipping_waiting(pick, register)
    chosen = select([_issue()], on_skip=lambda issue, why: skips.append((issue.external_id, why)))
    assert chosen is None
    assert skips == [("GH-291", "its draft waits on CI")]
    ready_on_ci_round.look_round(FakeGitHub({"tests": "in_progress"}), lambda *_: None, register)
    assert select([_issue()]) is None  # CI still running: still waiting


def test_red_ci_makes_issue_pickable_and_names_failed_checks(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC2: a red verdict frees the issue, and the retry's prompt names the failing CI checks."""
    register = _register(tmp_path)
    ready_on_ci_round.look_round(
        FakeGitHub({"tests": "failure", "lint": "success"}), lambda *_: None, register
    )
    chosen = ready_on_ci_round.skipping_waiting(pick, register)([_issue()])
    assert chosen is not None
    assert chosen.external_id == "GH-291"
    assert register.red("1312") == ["tests"]
    monkeypatch.setattr(ready_on_ci_round, "WAITING", register)
    note = retry_failures.note(lambda *_: str(tmp_path / "git"), "devorg/291", "1312")
    assert "check `tests`: failed on CI" in note


def test_green_ci_turns_draft_ready_and_issue_not_picked(tmp_path: pathlib.Path) -> None:
    """AC2/AC3: a green verdict turns the draft ready, and its ready PR holds the issue."""
    register = _register(tmp_path)
    github = FakeGitHub({"tests": "success"})
    outcomes = ready_on_ci_round.look_round(github, lambda *_: None, register)
    assert outcomes == {"1312": ready_on_ci.READY}
    assert github.ready == ["1312"]
    assert ready_on_ci_round.skipping_waiting(pick, register)([_issue(has_open_pr=True)]) is None
