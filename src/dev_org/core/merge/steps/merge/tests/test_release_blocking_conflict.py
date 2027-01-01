"""A PR in conflict that holds ready issues' files is released (issue #1411)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from dev_org.core.merge.steps.merge import MergeDecision, MergeState, PullRequest
from dev_org.core.merge.steps.merge.arm_every import ArmEvery
from dev_org.core.merge.steps.merge.conflict_release import ready_wanting
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

SHARED = "src/dev_org/entries/tui/view.py"


def _body(*files: str) -> str:
    lines = "\n".join(f"- {path}" for path in files)
    return f"## Expected files\n\n{lines}\n\n## Depends on\n\n- nothing\n"


@dataclass
class _Gateway:
    """A gateway with no conflict step and no engine to send a PR back to."""

    files: list[str]
    released: list[dict[str, str]] = field(default_factory=list)
    comments: list[tuple[str, str]] = field(default_factory=list)

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return list(self.files)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        self.released.append({"pr": pr, "branch": branch, "head_sha": head_sha, "issue": issue})
        return f"partial/{issue}/20261217T172400Z"

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


class _Pass(ArmEvery):
    """The arming step with every helper stubbed so only a refused update happens."""

    def __init__(self, gateway: _Gateway) -> None:
        self.state = MergeState(shadow_rounds=0)
        self.gateway = gateway
        self.events: list[tuple[str, dict[str, object], str]] = []

    def run_pass(self, decisions: Sequence[tuple[PullRequest, MergeDecision]]) -> MergeDecision:
        return self._arm_every(decisions, (None, set(), True), "m1")

    def _merge_status(self, pr: PullRequest) -> None:
        del pr

    def _rebase(self, pr: PullRequest) -> bool:
        del pr
        return False  # the branch update is always refused

    def _record(self, event_type: str, payload: dict[str, object], message: str) -> None:
        self.events.append((event_type, payload, message))

    def _no_candidate(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        stuck: set[str],
        passed_over: list[str],
        refused: Mapping[str, str],
    ) -> MergeDecision:
        del decisions, stuck, passed_over
        return MergeDecision(action="wait", reason="; ".join(f"{k}: {v}" for k, v in refused.items()))


def _run(gateway: _Gateway, board: list[BoardIssue]) -> _Pass:
    step = _Pass(gateway)
    step.ready_wanting = ready_wanting(board)
    pr = PullRequest(number="1353", branch="devorg/1338-tui-view", head_sha="abc123")
    step.run_pass([(pr, MergeDecision(action="arm", reason="green", pr="1353"))])
    return step


def _board() -> list[BoardIssue]:
    return [
        BoardIssue(external_id="1338", title="holder", body=_body(SHARED), has_open_pr=True),
        BoardIssue(external_id="1342", title="ready", labels=frozenset({"ready"}), body=_body(SHARED)),
        BoardIssue(external_id="1385", title="ready", labels=frozenset({"ready"}), body=_body(SHARED)),
        BoardIssue(external_id="1400", title="other", labels=frozenset({"ready"}), body=_body("docs/x.md")),
    ]


def test_conflicted_pr_holding_ready_files_is_released() -> None:
    """AC1: the work is tagged, the PR closed, and its issue handed back."""
    gateway = _Gateway(files=[SHARED])
    _run(gateway, _board())
    assert gateway.released == [
        {"pr": "1353", "branch": "devorg/1338-tui-view", "head_sha": "abc123", "issue": "1338"}
    ]


def test_release_names_pr_tag_and_freed_issues() -> None:
    """AC2: the trace and the PR comment name the PR, the tag and the issues it frees."""
    gateway = _Gateway(files=[SHARED])
    step = _run(gateway, _board())
    released = [event for event in step.events if event[0] == "merge.conflict_released"]
    assert len(released) == 1
    _, payload, message = released[0]
    tag = "partial/1338/20261217T172400Z"
    assert payload == {"pr": "1353", "issue": "1338", "tag": tag, "frees": ["1342", "1385"]}
    for text in (message, gateway.comments[0][1]):
        assert "PR #1353" in text
        assert "partial/1338/20261217T172400Z" in text
        assert "issue #1342" in text
        assert "issue #1385" in text
    assert gateway.comments[0][0] == "1353"


def test_conflicted_pr_no_ready_issue_needs_is_not_released_for_one() -> None:
    """AC3: a PR in conflict whose files no ready issue needs frees none.

    It starts its own issue again from main instead (issue #4497).
    """
    gateway = _Gateway(files=["src/elsewhere.py"])
    step = _run(gateway, _board())
    assert not [event for event in step.events if event[0] == "merge.conflict_released"]
    assert [event[0] for event in step.events][-1] == "merge.conflict_restarted"
