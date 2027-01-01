"""The loop's reads of issue and pull request state give up after a time limit (issue #5135).

Each read hands its ``gh`` call a ``timeout=``. When the call runs out of
time, the read gives the answer it already gives when it cannot read the
state: a dependency stays unreadable, so its issue waits; an expert file is
left out; and a branch whose pull requests cannot be listed is kept.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

from dev_org.adapters.gateway import dependency_reads
from dev_org.adapters.gateway.board_read import expert_reads
from dev_org.model.slices.expert_names import named_experts
from dev_org.service.hosts import workspace_wiring

if TYPE_CHECKING:
    import pytest


def _hang(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """A ``gh`` runner whose call always runs out of time, after checking it was given a limit."""
    assert kwargs.get("timeout"), "the read must pass a time limit"
    raise subprocess.TimeoutExpired(command, kwargs["timeout"])


def _closed_list(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """An empty list of closed issues; every other read runs out of time."""
    if command[1:3] == ["issue", "list"]:
        return subprocess.CompletedProcess(command, 0, stdout="[]", stderr="")
    return _hang(command, **kwargs)


def test_an_issue_read_that_times_out_is_unreadable() -> None:
    """AC2: ``issue_state`` gives "" (unreadable), never "no issue", when its call times out."""
    assert dependency_reads.issue_state("gh", "o/r", "7", run=_hang) == ""


def test_a_pull_request_read_that_times_out_is_unreadable() -> None:
    """AC2: ``pull_request_state`` gives "" (unreadable), never a state, when its call times out."""
    assert dependency_reads.pull_request_state("gh", "o/r", "7", run=_hang) == ""


def test_a_dependency_that_times_out_is_left_out_so_its_issue_waits() -> None:
    """AC2: a timed-out dependency gets no state, so the caller marks it unreadable and waits."""
    assert dependency_reads.closed_dependency_states("gh", "o/r", {"7"}, run=_closed_list) == {}


def test_an_expert_read_that_times_out_leaves_the_file_out() -> None:
    """AC2: ``expert_lines`` leaves out an expert whose read times out."""
    body = "## Acceptance criteria\n\n- [ ] 1. Grow experts/testing.md by a line.\n"
    assert named_experts(body) == ("experts/testing.md",)
    assert expert_reads.expert_lines("gh", "o/r", body, run=_hang) == {}


def test_open_pr_heads_that_time_out_keep_the_branch(monkeypatch: pytest.MonkeyPatch) -> None:
    """AC2: ``open_pr_heads`` gives None when its call times out, so the branch is not discarded."""
    monkeypatch.setattr("dev_org.service.hosts.workspace_wiring.shutil.which", lambda _name: "/usr/bin/gh")
    monkeypatch.setattr("dev_org.foundation.support.hub_repo.hub_repository", lambda: "o/r")
    monkeypatch.setattr("dev_org.service.hosts.gh_app_run.run_gh", _hang)
    assert workspace_wiring.open_pr_heads("devorg/7-x") is None
    assert workspace_wiring.branch_has_pr("devorg/7-x") is True
