"""A complete delivery that opens as a draft for its body is never released as a split (issue #3868).

A pull request opens as a draft when dev-org's own rebuilt body still fails
the pr-body check (issue #2263). On 24 December six complete, checked
deliveries were then closed and their issues marked ``needs:split``. These
tests run the real runner with a pr-body check that refuses every body: the
complete delivery keeps its draft open with the faults listed and its issue
keeps ``ready``, while a delivery cut short is still released.
"""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, Any, cast

from tests.test_partial_release_labels import FakeGitHub, GitHubReleasingGateway

from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import BudgetReachedEngine
from dev_org.core.delivery.steps.delivery.tests.test_pr_body_refused import _Engine, _Gateway, _repo
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL

if TYPE_CHECKING:
    import pathlib


class LabelledGateway(_Gateway):
    """The refusing-check gateway double, with issue labels, bodies and closed pull requests."""

    def __init__(self, labels: dict[str, set[str]]) -> None:
        """Start with the given labels, no bodies and nothing closed."""
        super().__init__()
        self.labels = labels
        self.bodies: list[str] = []
        self.closed: list[str] = []

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Record the body too, then open as the plain double does."""
        self.bodies.append(body)
        return super().open_pr(branch=branch, body=body, **fields)

    def update_pr_body(self, pr: str, body: str) -> None:
        """Keep the latest body."""
        del pr
        self.bodies.append(body)

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Close the draft under a tag, as the real gateway releases one."""
        del branch, head_sha
        self.closed.append(pr)
        return f"partial/{issue}/t1"

    def add_issue_label(self, external_id: str, label: str) -> None:
        """Add one label."""
        self.labels.setdefault(external_id, set()).add(label)

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off."""
        self.labels.setdefault(external_id, set()).discard(label)


def _kinds(events: list[dict[str, object]]) -> list[object]:
    """The trace's event kinds, in order."""
    return [event["event_type"] for event in events]


def _deliver_complete(tmp_path: pathlib.Path) -> tuple[LabelledGateway, list[dict[str, object]]]:
    """Run one complete delivery whose body the pr-body check always refuses."""
    gateway = LabelledGateway({"GH-347": {READY_LABEL}})
    events: list[dict[str, object]] = []
    runner = DeliveryRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", gateway),
        engine=cast("Any", _Engine()),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    )
    with suppress(DeliveryError):  # the double gateway may stop the run after the PR opens
        runner.deliver(external_id="GH-347")
    return gateway, events


def test_a_complete_draft_with_body_faults_stays_open_and_keeps_ready(tmp_path: pathlib.Path) -> None:
    """AC1: the draft stays open, its body lists the faults, and the issue keeps ``ready``."""
    gateway, events = _deliver_complete(tmp_path)

    assert gateway.drafts == [True]
    assert "BLOCK: no Made by: line" in gateway.bodies[-1]
    assert gateway.closed == []
    assert gateway.labels["GH-347"] == {READY_LABEL}
    assert "delivery.draft_kept_for_retry" in _kinds(events)
    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    assert cast("dict[str, object]", ended[-1]["payload"])["draft_kept"] is True


def test_a_complete_draft_is_kept_and_a_partial_one_still_released(tmp_path: pathlib.Path) -> None:
    """AC2: a complete outcome with a failing body leaves no split mark; a partial one is released."""
    (tmp_path / "complete").mkdir()
    (tmp_path / "partial").mkdir()
    _, complete_events = _deliver_complete(tmp_path / "complete")
    assert "delivery.release_split_marked" not in _kinds(complete_events)
    assert "delivery.partial_released" not in _kinds(complete_events)

    github = FakeGitHub({"GH-77": {READY_LABEL}})
    partial_events: list[dict[str, object]] = []
    workspace = _repo(tmp_path / "partial")
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=GitHubReleasingGateway(github),
        engine=cast("Any", BudgetReachedEngine()),
        engine_budget_s=30,
        event_sink=partial_events.append,
    )
    runner.deliver(external_id="GH-77")

    assert "delivery.partial_released" in _kinds(partial_events)
    assert "delivery.release_split_marked" in _kinds(partial_events)
    assert NEEDS_SPLIT_LABEL in github.labels["GH-77"]
