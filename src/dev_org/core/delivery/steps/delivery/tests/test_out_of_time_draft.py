"""An attempt out of time leaves GitHub a released draft that does not hold its issue (issue #6516).

GIT-R18 says an attempt that runs out of time opens its pull request as a
draft labelled ``partial`` and ``needs:split``; DEL-R6 says a partial
delivery is a draft labelled ``partial``; GIT-R31 says dev-org then keeps the
work under a tag and closes the draft, so the issue is free again. Each test
runs one whole ``deliver`` in a real git working copy with a bare origin. The
engine commits a step and reports its time spent; a gateway double records,
in order, every call that would reach GitHub.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.core.delivery.steps.delivery import LABEL_NEEDS_SPLIT, LABEL_PARTIAL, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_partial_delivery_is_a_labelled_draft import (
    _Gateway,
    _OutOfTimeEngine,
    _repo,
)

if TYPE_CHECKING:
    import pathlib

ISSUE = "GH-6516"


class _ReleasingGateway(_Gateway):
    """The recording double, able to release a draft as GitHub's gateway does (GIT-R31)."""

    def __init__(self) -> None:
        """Start with nothing opened, released or closed."""
        super().__init__()
        self.calls: list[str] = []
        self.released: list[dict[str, str]] = []
        self.issue_updates: list[dict[str, object]] = []

    def open_pr(self, **fields: object) -> str:
        """Record the request in the call order, and answer with the new pull request."""
        pr = super().open_pr(**fields)
        self.calls.append(f"open_pr {pr}")
        return pr

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Tag the head, close the draft, and record the release."""
        self.calls.append(f"release_partial_pr {pr}")
        self.released.append({"pr": pr, "branch": branch, "head_sha": head_sha, "issue": issue})
        return f"partial/{issue}/t{len(self.released)}"

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Record any change to the issue, so a closed issue would show."""
        self.calls.append(f"update_issue {external_id}")
        self.issue_updates.append(fields)


@pytest.fixture
def delivered(tmp_path: pathlib.Path) -> tuple[_ReleasingGateway, dict[str, object], list[dict[str, Any]]]:
    """One delivery whose engine runs out of time; the gateway, the result and the journal."""
    gateway = _ReleasingGateway()
    events: list[dict[str, Any]] = []
    runner = DeliveryRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", gateway),
        engine=cast("Any", _OutOfTimeEngine()),
        engine_budget_s=60,
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    )
    runner.claims_root = tmp_path / "claims"
    return gateway, runner.deliver(external_id=ISSUE), events


def test_an_out_of_time_attempt_opens_one_draft_labelled_partial_and_needs_split(
    delivered: tuple[_ReleasingGateway, dict[str, object], list[dict[str, Any]]],
) -> None:
    """AC1: the one pull request opened is a draft carrying both labels."""
    gateway, result, _ = delivered

    assert result["partial"] is True
    [opened] = gateway.opened
    assert opened["draft"] is True
    assert {LABEL_PARTIAL, LABEL_NEEDS_SPLIT} <= set(cast("tuple[str, ...]", opened["labels"]))


def test_the_out_of_time_draft_body_ends_on_the_part_of_line(
    delivered: tuple[_ReleasingGateway, dict[str, object], list[dict[str, Any]]],
) -> None:
    """AC2: the draft's body ends with ``Part of #6516, which stays open.`` (GIT-R16)."""
    gateway, _, _ = delivered

    [opened] = gateway.opened
    last = str(opened["body"]).rstrip().splitlines()[-1].strip()
    assert last == "Part of #6516, which stays open."


def test_the_out_of_time_draft_is_released_at_once_and_the_issue_stays_open(
    delivered: tuple[_ReleasingGateway, dict[str, object], list[dict[str, Any]]],
) -> None:
    """AC3: the same attempt releases its draft right after opening it, and never closes the issue (GIT-R31)."""
    gateway, result, events = delivered

    # Between the two the issue only gains its list of changed files, never a closing state.
    pr_calls = [call for call in gateway.calls if not call.startswith("update_issue")]
    assert pr_calls == ["open_pr PR-1", "release_partial_pr PR-1"]
    [released] = gateway.released
    assert (released["pr"], released["branch"], released["issue"]) == ("PR-1", result["branch"], ISSUE)
    [journaled] = [event for event in events if event.get("event_type") == "delivery.partial_released"]
    assert journaled["payload"]["tag"] == f"partial/{ISSUE}/t1"
    assert all("state" not in fields for fields in gateway.issue_updates)
