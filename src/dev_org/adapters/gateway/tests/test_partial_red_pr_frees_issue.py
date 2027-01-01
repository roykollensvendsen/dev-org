"""A red ``partial`` pull request is closed so its issue is picked again (issue #1504)."""

from __future__ import annotations

from dev_org.adapters.gateway.github_ci_handback import red_partials_released_on
from dev_org.core.merge.ci.red_pr_sweep import PARTIAL_RELEASED_EVENT, RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.model.board.board import BoardIssue, eligible
from dev_org.model.names.labels import PARTIAL_LABEL, READY_LABEL

HEAD = "abc123def4567890"


class FakeGitHub:
    """One open ``partial`` delivery PR for issue 1440, with CI as the test says."""

    def __init__(self, *, failed: bool, running: bool) -> None:
        self.prs: list[dict[str, object]] = [
            {"number": "1496", "branch": "devorg/1440-x", "head_sha": HEAD, "labels": [PARTIAL_LABEL]}
        ]
        self.failed = failed
        self.running = running
        self.comments: list[tuple[str, str]] = []
        self.released: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self.prs)

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        return [{"name": "tests", "head_sha": HEAD, "pr": pr}] if self.failed else []

    def checks_in_progress(self, *, pr: str) -> bool:
        return self.running and bool(pr)

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "labels": [READY_LABEL]}

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        assert (branch, head_sha) == ("devorg/1440-x", HEAD)
        self.released.append(pr)
        self.prs = [p for p in self.prs if p["number"] != pr]
        return f"partial/{issue}/now"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))

    def mark_pr_draft(self, pr: str) -> None:
        raise AssertionError(pr)

    def add_issue_label(self, external_id: str, label: str) -> None:
        raise AssertionError((external_id, label))


def _sweep(
    github: FakeGitHub, events: list[tuple[str, dict[str, object]]], live: frozenset[str] = frozenset()
) -> RedPrSweep:
    return RedPrSweep(
        source=list,
        emit=lambda event, payload: events.append((event, payload)),
        register=WaitingDrafts(),
        release=red_partials_released_on(lambda: github, live.__contains__),
    )


def _issue(github: FakeGitHub) -> BoardIssue:
    open_pr = any(str(p["branch"]).startswith("devorg/1440-") for p in github.list_open_prs())
    return BoardIssue(
        external_id="1440",
        title="t",
        labels=frozenset({READY_LABEL}),
        has_open_pr=open_pr,
        body="## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n",
    )


def test_red_partial_pr_is_closed_and_its_issue_is_picked() -> None:
    github = FakeGitHub(failed=True, running=False)
    assert eligible(_issue(github)) is not None
    events: list[tuple[str, dict[str, object]]] = []
    _sweep(github, events)()
    assert github.released == ["1496"]
    assert [target for target, _ in github.comments] == ["1496", "1440"]
    assert all("`tests`" in body and "PR #1496 is the earlier attempt" in body for _, body in github.comments)
    assert (PARTIAL_RELEASED_EVENT, {"issue": "1440", "pr": "1496"}) in events
    assert eligible(_issue(github)) is None


def test_red_partial_pr_a_delivery_continues_stays_open() -> None:
    """On 20 December PR #2188 was closed under the delivery fixing it (issue #2196)."""
    github = FakeGitHub(failed=True, running=False)
    events: list[tuple[str, dict[str, object]]] = []
    _sweep(github, events, live=frozenset({"1440"}))()
    assert github.released == []
    assert github.comments == []
    assert events == []
    assert eligible(_issue(github)) is not None


def test_green_or_running_partial_pr_stays_open() -> None:
    for github in (FakeGitHub(failed=False, running=False), FakeGitHub(failed=True, running=True)):
        _sweep(github, [])()
        assert github.released == []
        assert github.comments == []
        assert eligible(_issue(github)) is not None
