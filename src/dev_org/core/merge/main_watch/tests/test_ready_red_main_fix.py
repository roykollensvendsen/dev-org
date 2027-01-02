"""A green draft that fixes a red main is readied and armed, any other draft is left (issue #6806).

On 02.01 PR #6804 fixed the red main of issue #6795 within 40 minutes, but it
ended as a ``partial`` draft and waited for a person to mark it ready.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_watch import MainRun, Merge
from dev_org.core.merge.main_watch.main_watch_step import MainWatchStep
from dev_org.core.merge.main_watch.red_fix_ready import READIED_EVENT

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

T0 = dt.datetime(2027, 1, 2, 4, 4, tzinfo=dt.UTC)
TEST = "src/dev_org/core/observe/log/log/tests/test_inbox.py::test_an_outside_issue_waits_in_the_inbox"
RED_ISSUE = "6795"

_PARTIAL_BODY = (
    "Status: waiting on CI.\n\n## Intent\nMain turns green again.\n\n"
    "This change does not finish the issue, which stays open.\n\nPart of #6795, which stays open."
)


def _draft(number: str, branch: str, head: str) -> dict[str, object]:
    return {
        "number": number,
        "branch": branch,
        "draft": True,
        "head_sha": head,
        "body": _PARTIAL_BODY,
        "labels": ["partial"],
    }


class StandInGitHub:
    """GitHub as the main watch sees it: a red main, its open issue and three drafts."""

    def __init__(self) -> None:
        self.prs = [
            _draft("6804", "devorg/6795-main-is-red-src-dev-org-core", "a" * 40),
            _draft("6805", "devorg/6750-an-other-issue", "c" * 40),
            _draft("6808", "devorg/6795-main-is-red-second-try", "d" * 40),
        ]
        self.checks = {"a" * 40: "success", "c" * 40: "success", "d" * 40: "in_progress"}
        self.bodies: dict[str, str] = {}
        self.unlabelled: list[str] = []
        self.readied: list[str] = []
        self.armed: list[str] = []

    def main_runs(self) -> list[MainRun]:
        return [MainRun("b" * 40, T0, green=False, failing_tests=(TEST,), run_id="601")]

    def main_run_logs(self, run_id: str) -> list[str]:
        del run_id
        return []

    def main_merges(self) -> list[Merge]:
        return []

    def open_issue_titled(self, mark: str) -> str | None:
        return RED_ISSUE if mark.startswith("Main is red") else None

    def revert_pr_open(self) -> bool:
        return False

    def file_main_issue(self, *, title: str, body: str, labels: Sequence[str]) -> str:
        del title, body, labels
        return "0"  # never reached: the watch's issue is open already

    def add_issue_comment(self, external_id: str, body: str) -> None:
        del external_id, body

    def open_revert_pr(self, *, merge: Merge, reason: str) -> str:
        del merge, reason
        return "0"

    def close_main_issue(self, number: str, *, comment: str) -> None:
        del number, comment

    def close_revert_prs(self, *, comment: str) -> list[str]:
        del comment
        return []

    def list_open_prs(self) -> list[dict[str, object]]:
        return self.prs

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return {"checks": self.checks[sha]}

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        if "partial" in labels:
            self.unlabelled.append(pr)

    def mark_pr_ready(self, pr: str) -> None:
        self.readied.append(pr)

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        del actor, context
        self.armed.append(pr)


def test_a_green_draft_for_a_red_main_issue_is_readied_and_armed_and_others_left() -> None:
    """Only the green draft on the red-main issue's branch turns ready, is armed, and writes ``merge.readied``."""
    github = StandInGitHub()
    events: list[tuple[str, dict[str, object]]] = []
    watch = MainWatchStep(github, lambda name, payload: events.append((name, payload)), now=lambda: T0)
    watch.fixes = github

    assert watch.look() is True

    assert github.readied == ["6804"]
    assert github.armed == ["6804"]
    assert github.unlabelled == ["6804"]
    assert github.bodies["6804"].rstrip().endswith("Closes #6795")
    assert "stays open" not in github.bodies["6804"]
    assert "Status:" not in github.bodies["6804"]
    readied = [payload for name, payload in events if name == READIED_EVENT]
    assert readied == [{"pr": "6804", "issue": RED_ISSUE, "head": "a" * 40}]


def test_a_watch_without_a_fix_gateway_leaves_every_draft() -> None:
    """A caller that does not hand the watch a gateway for fixes keeps the old behaviour."""
    github = StandInGitHub()
    watch = MainWatchStep(github, lambda *_: None, now=lambda: T0)

    watch.look()

    assert github.readied == []
    assert github.armed == []
