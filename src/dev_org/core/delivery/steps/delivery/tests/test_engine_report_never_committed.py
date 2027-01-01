"""The engine's report never reaches a commit, and its removal is on the trace (GIT-R27, issue #6336).

The engine leaves ``.devorg/report.json`` in its working copy. Dev-org reads
it, removes it, and never commits it. These tests run the runner's own
``deliver`` on a real git copy with a bare origin and no ignore file, with
only the board as a stand-in, so they prove the rule on the real flow.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.engine_report import REMOVED_EVENT
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _repo
from dev_org.core.delivery.steps.delivery.tests.test_engine_report_not_committed import (
    INTENT,
    REPORT,
    _CommitsEverything,
    _committed_anywhere,
    _LeavesItUncommitted,
)
from dev_org.core.delivery.steps.delivery.tests.test_uncommitted_work_kept import (
    _Board,
    _git,
    _project,
    _runner,
)
from dev_org.model.contracts.adapter_contracts.engine import REPORT_PATH

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.steps.delivery import DeliveryRunner


class _BodyBoard(_Board):
    """The board double that keeps the body of each pull request it opens."""

    def __init__(self) -> None:
        """Start having opened no pull request."""
        super().__init__()
        self.bodies: list[str] = []

    def open_pr(self, *, branch: str, **fields: object) -> str:
        """Keep the body, then open the pull request as the double does."""
        self.bodies.append(str(fields.get("body", "")))
        return super().open_pr(branch=branch, **fields)


def _watched(runner: DeliveryRunner) -> tuple[list[dict[str, object]], _BodyBoard]:
    """Let the runner's trace and pull request bodies be read by the test."""
    events: list[dict[str, object]] = []
    board = _BodyBoard()
    runner.event_sink = events.append
    runner.gateway = board
    return events, board


def test_uncommitted_report_reaches_no_commit(tmp_path: pathlib.Path) -> None:
    """AC1: an engine that commits nothing leaves a branch, and a leftover commit, without the report."""
    _project(tmp_path)
    engine = _LeavesItUncommitted()

    result = _runner(tmp_path, engine).deliver(external_id="GH-6336")

    branch = str(result["branch"])
    tree = tmp_path / "trees" / branch
    _, leftover_files = _git(tree, "show", "--name-only", "--format=", engine.leftover)
    assert leftover_files, "dev-org made no leftover commit"
    assert REPORT not in leftover_files.split(), "GIT-R8: the leftover commit staged the engine's report"
    assert _committed_anywhere(tmp_path / "origin.git", branch, REPORT) == [], (
        "GIT-R27: the report was pushed"
    )


def test_committed_report_is_removed_and_recorded(tmp_path: pathlib.Path) -> None:
    """AC2: a report the engine committed is not in the branch's newest tree, and the trace says so."""
    _repo(tmp_path)
    runner = _runner(tmp_path, _CommitsEverything())
    events, _ = _watched(runner)

    result = runner.deliver(external_id="GH-6336")

    branch = str(result["branch"])
    origin = tmp_path / "origin.git"
    assert _git(origin, "cat-file", "-e", f"{branch}:docs/note.md")[0] == 0, "the change itself was lost"
    assert _git(origin, "cat-file", "-e", f"{branch}:{REPORT}")[0] != 0, "GIT-R27: the newest tree holds it"
    removed = [event for event in events if event["event_type"] == REMOVED_EVENT]
    assert len(removed) == 1, "the record does not say the report was removed"
    payload = removed[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["path"] == REPORT
    assert payload["commits"], "the record names no commit the report was taken out of"


def test_report_is_read_before_it_is_removed(tmp_path: pathlib.Path) -> None:
    """AC3: the report's intent reaches the pull request, and the file is gone from the working copy."""
    _project(tmp_path)
    runner = _runner(tmp_path, _LeavesItUncommitted())
    events, board = _watched(runner)

    result = runner.deliver(external_id="GH-6336")

    tree = tmp_path / "trees" / str(result["branch"])
    assert not (tree / REPORT_PATH).exists(), "GIT-R27: the report stayed in the working copy"
    assert any(INTENT in body for body in board.bodies), "the report's intent never reached the pull request"
    assert not [event for event in events if event["event_type"] == REMOVED_EVENT], "nothing was committed"
