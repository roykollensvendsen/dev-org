"""An issue edited while its attempt runs leaves that attempt as it started (issue #6246).

BOARD-R42: an edit to an issue while an attempt runs must not change the
attempt; it goes on with the text it started with. dev-org notices the edit at
its next look and writes one line in the log, under ``issue.edited``. These
tests run the real delivery runner with an engine that rewrites the criteria
midway, and the real board loop over looks with and without an edit.
"""

from __future__ import annotations

import threading
from contextlib import suppress
from typing import TYPE_CHECKING, Any, cast

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_criteria_changed_note import (
    STARTED,
    _criteria_part,
    _EditingEngine,
    _Gateway,
    _repo,
)
from dev_org.core.observe.log.log import FileLogStore, LoopLog
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: The criteria as someone rewrites them while the attempt runs: one reworded, one added.
REWRITTEN = STARTED.replace("show an example", "show a diagram") + "- [ ] 3. The docs list every flag\n"


def _rewrite(gateway: _Gateway) -> None:
    gateway.issue = {**gateway.issue, "body": REWRITTEN, "revision": "2026-12-31T10:00:00Z"}


class _JudgedRunner(DeliveryRunner):
    """The real runner, keeping every issue body its criteria were judged on."""

    judged: list[str]

    def _criterion_evidence(self, issue: dict[str, object], **fields: Any) -> Any:
        """Keep the body the attempt judges, then judge it as the runner does."""
        self.judged.append(str(issue.get("body") or ""))
        return super()._criterion_evidence(issue, **fields)


def test_an_attempt_is_judged_on_the_criteria_it_started_with(tmp_path: pathlib.Path) -> None:
    """AC1: criteria rewritten midway change neither the judged text nor the body's criteria."""
    gateway = _Gateway()
    runner = _JudgedRunner(
        workspace=_repo(tmp_path),
        gateway=cast("Any", gateway),
        engine=cast("Any", _EditingEngine(lambda: _rewrite(gateway))),
        engine_budget_s=60,
        verify_commands=("true",),
        worktrees_root=tmp_path / "trees",
    )
    runner.judged = []

    with suppress(DeliveryError):  # the double gateway may stop the run after the PR opens
        runner.deliver(external_id="GH-6246")

    assert gateway.issue["body"] == REWRITTEN  # the edit really landed while the engine ran
    assert runner.judged == [STARTED]
    criteria = "\n".join(_criteria_part(gateway.bodies[-1]))
    assert "show an example" in criteria
    assert "show a diagram" not in criteria
    assert "list every flag" not in criteria


def _issue(body: str) -> BoardIssue:
    """A ready slice on the board with ``body`` as its text and the one file it changes."""
    return BoardIssue(
        external_id="13",
        title="Improve the docs",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=body + "\n## Expected files\n\n- docs.md\n\n## Depends on\n\n- nothing\n",
    )


def _looks(tmp_path: pathlib.Path, boards: list[BoardIssue]) -> list[dict[str, object]]:
    """Run one look per board while the first look's attempt still runs; return the edit lines."""
    log = LoopLog(FileLogStore(tmp_path), "example/docs")
    running = threading.Event()
    released = threading.Event()
    looked: list[BoardIssue] = []

    def fetch() -> list[BoardIssue]:
        looked.append(boards[min(len(looked), len(boards) - 1)])
        if len(looked) >= len(boards):
            released.set()  # only the last look lets the attempt end
        return [looked[-1]]

    def deliver(_issue: BoardIssue) -> None:
        running.set()
        released.wait(timeout=10)

    def pause(_seconds: float) -> None:
        running.wait(timeout=10)  # every later look comes while the attempt runs

    loop = BoardLoop(fetch=fetch, deliver=deliver, log=log, max_concurrent=1)
    loop.run(max_cycles=len(boards), sleep=cast("Callable[[float], None]", pause), interval_s=60)
    return [dict(r.payload) for r in log.store.read_all() if r.event_type == "issue.edited"]


def test_the_next_look_writes_one_issue_edited_line_and_a_quiet_look_none(tmp_path: pathlib.Path) -> None:
    """AC2: an edit mid-attempt gives exactly one line over later looks; no edit gives none."""
    first = _issue(STARTED)
    edited = _issue(REWRITTEN)

    lines = _looks(tmp_path / "edited", [first, edited, edited, edited])
    quiet = _looks(tmp_path / "quiet", [first, first, first, first])

    assert lines == [
        {
            "change": ["the body"],
            "by": "someone else",
            "next": "attempt 1 goes on with the text it started with",
        }
    ]
    assert quiet == []


def test_issue_edited_is_in_the_log_catalogue_with_its_payload() -> None:
    """AC3: the catalogue names ``issue.edited`` and the three fields every such line carries."""
    entry = EVENT_CATALOGUE["issue.edited"]

    assert entry["words"] == ["issue edited"]
    assert entry["required_payload"] == ["change", "by", "next"]
