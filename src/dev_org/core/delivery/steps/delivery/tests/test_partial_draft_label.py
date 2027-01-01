"""The labels a delivery's pull request is opened with (DEL-R6, GIT-R18, issue #6244).

A delivery whose criteria are not all met opens a draft labelled
``partial``; one that runs out of engine time adds ``needs:split``; a
complete delivery opens a pull request with neither. A draft without its
labels is never released and holds its issue. Each test runs one whole
``deliver`` in a real git working copy, with the gateway double of
``test_partial_delivery_is_a_labelled_draft`` recording the request that
would reach GitHub.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.delivery.steps.delivery import LABEL_NEEDS_SPLIT, LABEL_PARTIAL, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_partial_delivery_is_a_labelled_draft import (
    _CompleteEngine,
    _Gateway,
    _OutOfTimeEngine,
    _repo,
)

if TYPE_CHECKING:
    import pathlib

ISSUE = "GH-6244"

#: Any line GitHub could read as closing an issue.
CLOSING_LINE = re.compile(r"^\s*(close[sd]?|fix(e[sd])?|resolve[sd]?)\b", re.IGNORECASE | re.MULTILINE)


class _GatewayWithCriteria(_Gateway):
    """The same double, for an issue naming one acceptance criterion."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields, with a criterion no engine report checks."""
        body = "Improve the docs.\n\n## Acceptance criteria\n\n- [ ] 1. A test proves the docs step.\n"
        return {"external_id": external_id, "title": "Improve the docs", "body": body}


def _opened(tmp_path: pathlib.Path, engine: object, gateway: _Gateway) -> dict[str, object]:
    """Run one delivery and return the only pull request it asked for."""
    runner = DeliveryRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", gateway),
        engine=cast("Any", engine),
        engine_budget_s=60,
        worktrees_root=tmp_path / "trees",
    )
    runner.deliver(external_id=ISSUE)
    assert len(gateway.opened) == 1
    return gateway.opened[0]


def _labels(opened: dict[str, object]) -> tuple[str, ...]:
    """The labels the pull request was asked to open with."""
    return tuple(cast("tuple[str, ...]", opened["labels"]))


def test_unmet_criteria_open_a_draft_labelled_partial_with_no_closing_line(tmp_path: pathlib.Path) -> None:
    """AC1: an unchecked criterion leaves a ``partial`` draft whose body closes nothing."""
    opened = _opened(tmp_path, _CompleteEngine(), _GatewayWithCriteria())

    assert opened["draft"] is True
    assert LABEL_PARTIAL in _labels(opened)
    assert LABEL_NEEDS_SPLIT not in _labels(opened)  # it did not run out of time
    assert CLOSING_LINE.search(str(opened["body"])) is None


def test_an_out_of_time_draft_carries_partial_and_needs_split(tmp_path: pathlib.Path) -> None:
    """AC2: running out of engine time labels the draft both ``partial`` and ``needs:split``."""
    opened = _opened(tmp_path, _OutOfTimeEngine(), _Gateway())

    assert opened["draft"] is True
    assert {LABEL_PARTIAL, LABEL_NEEDS_SPLIT} <= set(_labels(opened))


def test_a_complete_delivery_opens_a_pull_request_with_neither_label(tmp_path: pathlib.Path) -> None:
    """AC3: a complete delivery is no draft and carries neither label."""
    opened = _opened(tmp_path, _CompleteEngine(), _Gateway())

    assert opened["draft"] is False
    assert LABEL_PARTIAL not in _labels(opened)
    assert LABEL_NEEDS_SPLIT not in _labels(opened)
