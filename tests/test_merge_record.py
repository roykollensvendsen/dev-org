"""Every merge leaves one merged comment and one ``pr.merged`` event (GIT-R23, issue #5544).

A fake GitHub holds open pull requests, the issue comments and the merge facts.
The merge service runs its pass against it, as the loop's merge pass does, and
the issue and the event trace are read afterwards.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

from dev_org.core.comments.done import merged_comment_written, merged_marker
from dev_org.core.merge import MergePolicy, MergeService, MergeState, PullRequest

_NOW = datetime(2026, 12, 28, 9, 20, tzinfo=UTC)


class FakeGitHub:
    """Open PRs with their bodies, arming, merge facts and issue comments."""

    def __init__(self, numbers: list[str]) -> None:
        self.prs = {number: _pr(number) for number in numbers}
        self.merged: dict[str, str] = {}
        self.comments: dict[str, list[str]] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{**dataclasses.asdict(pr), "body": f"Closes #{pr.number}0"} for pr in self.prs.values()]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": []}

    def arm_auto_merge(self, *, pr: str, actor: str, context: object) -> None:
        del actor, context
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=True)

    def disarm_auto_merge(self, *, pr: str) -> None:
        self.prs[pr] = dataclasses.replace(self.prs[pr], auto_merge_armed=False)

    def merged_pull_request(self, *, pr: str) -> dict[str, object]:
        return {"merged": pr in self.merged, "merge_commit": self.merged.get(pr, "")}

    def main_head_sha(self) -> str:
        return "main"

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)

    def merge(self, pr: str) -> None:
        """GitHub merges a PR, armed or by the operator's hand."""
        del self.prs[pr]
        self.merged[pr] = f"d94b6f0{pr}"


def _pr(number: str, *, draft: bool = False) -> PullRequest:
    """One own, unprotected PR the merge gates pass unless it is a draft."""
    return PullRequest(
        number=number,
        branch=f"devorg-t-GH-{number}-fix",
        author="dev-org-app[bot]",
        draft=draft,
        required_checks=True,
        review_present=True,
        approvals=1,
        updated_at="2026-12-28T09:00:00Z",
    )


def _service(github: FakeGitHub) -> tuple[MergeService, list[tuple[str, dict[str, object]]]]:
    events: list[tuple[str, dict[str, object]]] = []
    service = MergeService(
        gateway=github,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False),
        state=MergeState(shadow_rounds=0),
        on_event=lambda kind, payload: events.append((kind, payload)),
        now=lambda: _NOW,
    )
    return service, events


def _merges(events: list[tuple[str, dict[str, object]]]) -> list[dict[str, object]]:
    return [payload for kind, payload in events if kind == "pr.merged"]


def _merged_comments(github: FakeGitHub, issue: str) -> list[str]:
    return [body for body in github.comments.get(issue, []) if "devorg:merged" in body]


def test_a_merge_dev_org_armed_leaves_one_comment_and_one_event() -> None:
    """Criterion 1: the issue holds one merged comment, the log one ``pr.merged``, naming all three."""
    github = FakeGitHub(["21"])
    service, events = _service(github)
    service.run_once()
    github.merge("21")

    service.run_once()

    assert _merges(events) == [
        {
            "pr": "21",
            "merge_commit": "d94b6f021",
            "by": "dev-org",
            "rule": "green_complete_unprotected",
            "approved_by": "nobody; this rule needs no approval",
            "issue": "210",
        }
    ]
    [comment] = _merged_comments(github, "210")
    assert comment.startswith("Merged by dev-org on 28 Dec at 09:20 UTC: pull request #21 is now on main.")
    assert "- Rule: checks green, complete, not protected." in comment
    assert "- Approved by: nobody; this rule needs no approval." in comment
    assert comment.rstrip().endswith(merged_marker("21"))


def test_a_later_look_writes_no_second_comment_or_event() -> None:
    """Criterion 2: more passes, and a service that lost its state, write nothing again."""
    github = FakeGitHub(["21"])
    service, events = _service(github)
    service.run_once()
    github.merge("21")
    service.run_once()

    service.run_once()
    service.run_once()
    forgetful, later = _service(github)  # a pass whose state was lost still finds the comment
    forgetful.state.seen_open = {"21": "210"}
    forgetful.run_once()

    assert [payload["pr"] for payload in _merges(events)] == ["21"]
    assert _merges(later) == []
    assert len(_merged_comments(github, "210")) == 1


def test_a_merge_by_hand_is_written_at_the_next_look_naming_the_operator() -> None:
    """Criterion 3: a PR the service never armed and GitHub merged gets both, by the operator."""
    github = FakeGitHub([])
    github.prs["30"] = _pr("30", draft=True)  # a draft is never armed; the operator merges it
    service, events = _service(github)
    service.run_once()
    github.merge("30")

    service.run_once()
    service.run_once()

    assert _merges(events) == [
        {
            "pr": "30",
            "merge_commit": "d94b6f030",
            "by": "operator",
            "rule": "by_hand",
            "approved_by": "the operator, by merging it",
            "issue": "300",
        }
    ]
    [comment] = _merged_comments(github, "300")
    assert comment.startswith("Merged by the operator on 28 Dec at 09:20 UTC")
    assert "- Rule: none. The operator merged by hand." in comment


def test_a_pr_closed_without_merging_writes_nothing() -> None:
    """Criterion 3: a PR gone unmerged is only forgotten."""
    github = FakeGitHub([])
    github.prs["31"] = _pr("31", draft=True)
    service, events = _service(github)
    service.run_once()
    del github.prs["31"]

    service.run_once()

    assert _merges(events) == []
    assert github.comments == {}
    assert service.state.seen_open == {}


def test_the_marker_names_the_pull_request() -> None:
    """Criterion 2: another pull request's merged comment on the same issue is not this one's."""
    assert merged_comment_written([f"text\n{merged_marker('7')}\n"], "7")
    assert not merged_comment_written([f"text\n{merged_marker('70')}\n"], "7")
