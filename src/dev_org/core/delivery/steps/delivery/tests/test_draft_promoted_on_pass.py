"""A passing retry turns its kept draft ready (issue #1158).

On 16 December a second attempt passed, and the trace said its pull request
was ready, but the pull request stayed a draft with the first attempt's text.
These tests run a failed then a passing attempt against a fake GitHub, and
check the text, the draft state and the trace.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.core.delivery.steps.delivery.tests.test_draft_body_refreshed import (
    _failing_check,
    _Gateway,
    _repo,
    _StepEngine,
)

if TYPE_CHECKING:
    import pathlib

from dev_org.adapters.gateway import pr_ready
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.merge.drafts import draft_promote
from dev_org.model.board.lifecycle import CriterionEvidence


class _GitHub(_Gateway):
    """A fake GitHub: one PR per branch, a draft flag, and an optional refused step."""

    def __init__(self, refuse: str = "") -> None:
        """Start with no PRs; ``refuse`` names a step GitHub turns down."""
        super().__init__()
        self.drafts: dict[str, bool] = {}
        self.refuse = refuse

    def read_issue(self, external_id: str) -> dict[str, object]:
        """An issue with one acceptance criterion the docs step meets."""
        return {
            "external_id": external_id,
            "title": "Improve the docs",
            "body": "Improve the docs.\n\n## Acceptance criteria\n\n- [ ] 1. The docs gain a step.\n",
        }

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Open one PR per branch; a later call returns it untouched, like GitHub."""
        known = branch in self.prs
        pr = super().open_pr(branch=branch, body=body)
        if not known:
            self.drafts[pr] = bool(fields.get("draft"))
        return pr

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Replace a PR's body, unless refused."""
        if self.refuse == "edit":
            msg = "422 body refused"
            raise RuntimeError(msg)
        super().edit_pr_body(pr=pr, body=body)

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        """Labels are not tracked here."""
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        """Take a PR out of draft, unless refused."""
        if self.refuse == "ready":
            msg = "403 resource not accessible"
            raise RuntimeError(msg)
        self.drafts[pr] = False


class _CheckedRunner(DeliveryRunner):
    """A delivery runner whose one criterion is always checked, so a passing check means complete."""

    def _criterion_evidence(self, *args: object, **kwargs: object) -> tuple[CriterionEvidence, ...]:
        """The one criterion, checked."""
        del args, kwargs
        return (CriterionEvidence(n=1, text="The docs gain a step.", evidence="Checked: test_docs passed."),)


def _runner(
    tmp_path: pathlib.Path, gateway: _GitHub, engine: _StepEngine, check: str, events: list[Any]
) -> Any:
    """A delivery runner on the shared repository with one local check, its one criterion checked."""
    return _CheckedRunner(
        workspace=tmp_path / "work",
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        verify_commands=(check,),
        worktrees_root=tmp_path / "trees",
        event_sink=events.append,
    )


def _passing_check(tmp_path: pathlib.Path) -> str:
    """A local check command that passes."""
    script = tmp_path / "check-pass.sh"
    script.write_text("#!/bin/sh\necho 'all passed'\nexit 0\n")
    script.chmod(0o755)
    return str(script)


def _two_attempts(tmp_path: pathlib.Path, gateway: _GitHub) -> tuple[str, list[dict[str, Any]], object]:
    """A failed attempt that keeps a draft, then a passing one; the PR, the events, the second result."""
    _repo(tmp_path)
    engine = _StepEngine()
    events: list[dict[str, Any]] = []
    first = _runner(tmp_path, gateway, engine, _failing_check(tmp_path, "test_first"), events).deliver(
        external_id="GH-1158"
    )
    pr = str(first["pr"])
    assert gateway.drafts[pr] is True
    events.clear()
    try:
        second: object = _runner(tmp_path, gateway, engine, _passing_check(tmp_path), events).deliver(
            external_id="GH-1158"
        )
    except DeliveryError as error:
        second = error
    return pr, events, second


def test_a_passing_second_attempt_turns_the_draft_ready_with_new_text(tmp_path: pathlib.Path) -> None:
    """AC1, AC3: the draft gets this attempt's text and closing line, turns ready, then ``pr.opened``."""
    gateway = _GitHub()
    pr, events, second = _two_attempts(tmp_path, gateway)

    assert isinstance(second, dict)
    assert second["draft"] is False
    assert gateway.drafts[pr] is False
    body = gateway.bodies[pr]
    assert "test_first" not in body
    assert "GH-1158" in body or "#1158" in body
    opened = [e for e in events if e["event_type"] == "pr.opened"]
    assert opened
    assert opened[-1]["payload"]["draft"] is False


def test_a_refused_mark_ready_leaves_the_draft_with_the_reason_in_the_trace(tmp_path: pathlib.Path) -> None:
    """AC2, AC3: GitHub refuses "mark ready"; the PR stays a draft, never recorded as ready."""
    gateway = _GitHub(refuse="ready")
    pr, events, second = _two_attempts(tmp_path, gateway)

    assert isinstance(second, DeliveryError)
    assert gateway.drafts[pr] is True
    assert not [e for e in events if e["event_type"] == "pr.opened"]
    ended = [e for e in events if e["event_type"] == "delivery.ended"]
    assert "403 resource not accessible" in str(ended[-1]["payload"])


def test_a_refused_text_rewrite_stops_before_mark_ready() -> None:
    """AC2: when the text cannot be written, the pull request is never marked ready."""
    gateway = _GitHub(refuse="edit")
    gateway.drafts["PR-1"] = True

    why = draft_promote.promote(gateway, pr="PR-1", body="new")

    assert why is not None
    assert "422 body refused" in why
    assert gateway.drafts["PR-1"] is True
    with pytest.raises(DeliveryError, match="stays a draft"):
        draft_promote.require_ready(gateway, "PR-1", "new", DeliveryError)


def test_github_mark_ready_uses_graphql_and_reads_the_state_back() -> None:
    """AC1: the GitHub adapter turns a draft ready through GraphQL and confirms it."""
    state = {"draft": True}
    sent: list[object] = []

    def get(method: str, path: str) -> dict[str, object]:
        del method, path
        return {"draft": state["draft"], "node_id": "PR_node"}

    def graphql(query: str, variables: dict[str, object]) -> dict[str, object]:
        del query
        sent.append(variables)
        state["draft"] = False
        return {}

    pr_ready.mark_ready(get, graphql, "/repos/o/r/pulls/7")
    assert sent == [{"id": "PR_node"}]


def test_github_mark_ready_raises_when_the_pull_request_stays_a_draft() -> None:
    """AC2: a mutation GitHub silently ignores is still a refusal."""

    def get(method: str, path: str) -> dict[str, object]:
        del method, path
        return {"draft": True, "node_id": "PR_node"}

    with pytest.raises(RuntimeError, match="still shows as a draft"):
        pr_ready.mark_ready(get, lambda *_: {}, "/repos/o/r/pulls/7")
