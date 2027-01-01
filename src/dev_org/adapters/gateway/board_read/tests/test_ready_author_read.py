"""The delivery's own read of who last added ``ready`` to one issue (issue #6594).

These tests fake GitHub's answer to the one GraphQL call and read it through
``reads.ready_author``, the read the delivery asks right before its engine.
"""

from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

from dev_org.adapters.gateway.board_read import reads

REPO = "roykollensvendsen/dev-org"


def _labeled(login: str, at: str) -> dict[str, object]:
    return {
        "__typename": "LabeledEvent",
        "createdAt": at,
        "actor": {"login": login},
        "label": {"name": "ready"},
    }


def _answer(events: list[dict[str, object]], author: str = "roykollensvendsen") -> str:
    issue = {"author": {"login": author}, "timelineItems": {"nodes": events}}
    return json.dumps({"data": {"repository": {"issue": issue}}})


def _gh(stdout: str, code: int = 0) -> object:
    return lambda cmd, **_: SimpleNamespace(returncode=code, stdout=stdout, cmd=cmd)


def test_the_newest_ready_add_names_the_author() -> None:
    """The login of the newest ``ready`` add is the one the delivery judges."""
    events = [
        _labeled("roykollensvendsen", "2026-12-01T00:00:00Z"),
        _labeled("stranger", "2026-12-02T00:00:00Z"),
    ]

    assert reads.ready_author("gh", REPO, "GH-6594", run=_gh(_answer(events))) == "stranger"  # type: ignore[arg-type]


def test_no_ready_event_yet_names_the_issue_author() -> None:
    """GitHub's lagging label events leave the issue's own author to decide (issue #5326)."""
    assert reads.ready_author("gh", REPO, "6594", run=_gh(_answer([], author="stranger"))) == "stranger"  # type: ignore[arg-type]


def test_a_call_github_does_not_answer_reads_as_unknown() -> None:
    """A failed call, a bad answer or a timeout is ``None``, which the delivery refuses."""

    def _times_out(cmd: list[str], **_: object) -> object:
        raise subprocess.TimeoutExpired(cmd, 30)

    assert reads.ready_author("gh", REPO, "6594", run=_gh("", code=1)) is None  # type: ignore[arg-type]
    assert reads.ready_author("gh", REPO, "6594", run=_gh("not json")) is None  # type: ignore[arg-type]
    assert reads.ready_author("gh", REPO, "6594", run=_times_out) is None  # type: ignore[arg-type]
