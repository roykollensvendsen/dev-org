"""An issue whose closed attempts fail the same tests twice waits for a diagnosis (issue #6848).

A stand-in GitHub plays both CI and the board: the merge pass closes each red
``partial`` pull request on it, and the loop's pick reads the notes it left.
"""

from __future__ import annotations

from dev_org.adapters.gateway.github_ci_handback import red_partials_released_on
from dev_org.core.delivery.attempts.retry_gate import WAITS_FOR_DIAGNOSIS
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import PARTIAL_LABEL, READY_LABEL
from dev_org.service.loop.loop_wiring.kept_partial import SameFailureHold

HEAD = "abc123def4567890"
BOT = "dev-org-app[bot]"
FIRST = "src/x/tests/test_a.py::test_one"
SECOND = "src/x/tests/test_b.py::test_two"


class StandInGitHub:
    """Issue 6712 on the board, and one red ``partial`` PR at a time for it on CI."""

    def __init__(self) -> None:
        self.body = "## Why\n\nA change.\n"
        self.comments: list[dict[str, object]] = []
        self.prs: list[dict[str, object]] = []
        self.log = ""

    def attempt_fails(self, number: str, *tests: str) -> None:
        self.prs = [
            {"number": number, "branch": "devorg/6712-x", "head_sha": HEAD, "labels": [PARTIAL_LABEL]}
        ]
        self.log = "\n".join(f"FAILED {test} - AssertionError" for test in tests)

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self.prs)

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        return [{"name": "tests", "head_sha": HEAD, "pr": pr, "log": self.log}]

    def checks_in_progress(self, *, pr: str) -> bool:
        return not pr

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "labels": [READY_LABEL], "body": self.body}

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        self.prs = []
        return f"partial/{issue}/{pr}-{branch}-{head_sha}"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        if external_id == "6712":
            self.comments.append({"author": BOT, "body": body})

    def mark_pr_draft(self, pr: str) -> None:
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        raise AssertionError((external_id, label))

    def issue_comments_authored(self, external_id: str) -> list[dict[str, object]]:
        assert external_id == "6712"
        return list(self.comments)


def _pick(github: StandInGitHub) -> tuple[BoardIssue | None, list[tuple[str, str]]]:
    """One pick through the hold, over a board holding issue 6712 alone."""
    skipped: list[tuple[str, str]] = []
    select = SameFailureHold(lambda: github).selecting(lambda issues, **_: issues[0] if issues else None)
    issue = BoardIssue(external_id="6712", title="x", body=github.body)
    picked = select([issue], on_skip=lambda i, reason: skipped.append((i.external_id, reason)))
    return picked, skipped


def test_a_closed_red_partial_names_its_failing_tests_on_the_issue_and_in_the_next_brief() -> None:
    github = StandInGitHub()
    github.attempt_fails("6800", FIRST, SECOND)
    assert red_partials_released_on(lambda: github)() == [("6712", "6800")]
    assert f"`{FIRST}`" in str(github.comments[-1]["body"])
    assert f"`{SECOND}`" in str(github.comments[-1]["body"])
    picked, skipped = _pick(github)
    assert picked is not None
    assert not skipped
    assert picked.body.startswith("## The last attempt failed these tests")
    assert FIRST in picked.body
    assert SECOND in picked.body
    assert picked.body.endswith(github.body)


def test_two_closed_attempts_on_the_same_tests_wait_until_someone_comments_or_edits() -> None:
    github = StandInGitHub()
    for number in ("6800", "6801"):
        github.attempt_fails(number, FIRST, SECOND)
        red_partials_released_on(lambda: github)()
    picked, skipped = _pick(github)
    assert picked is None
    assert skipped == [("6712", WAITS_FOR_DIAGNOSIS)]
    github.comments.append({"author": "roykollensvendsen", "body": "The fixture is wrong; see main."})
    assert _pick(github)[0] is not None
    github.comments.pop()
    github.body += "\nA clearer criterion.\n"
    assert _pick(github)[0] is not None


def test_two_closed_attempts_on_different_tests_are_picked_again() -> None:
    github = StandInGitHub()
    github.attempt_fails("6800", FIRST)
    red_partials_released_on(lambda: github)()
    github.attempt_fails("6801", SECOND)
    red_partials_released_on(lambda: github)()
    picked, skipped = _pick(github)
    assert picked is not None
    assert not skipped
    assert SECOND in picked.body
