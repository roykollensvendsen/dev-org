"""An issue edited mid-attempt keeps its first brief and logs one edit (BOARD-R42, issue #6335).

The real board loop runs the real delivery runner on a lane. The engine
stand-in rewrites the issue's criteria while it works, then waits while the
loop takes the look after the edit and three more. The first attempt is then
counted as a retryable failure, so the loop's next attempt reads the issue
again. One shared issue text feeds both the board and the gateway.
"""

from __future__ import annotations

import pathlib
import threading
from contextlib import suppress
from typing import Any, cast

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_criteria_changed_note import _git, _repo
from dev_org.core.observe.log.log import FileLogStore, LoopLog
from dev_org.model.board.board import BoardIssue

STARTED = (
    "## Why\n\nThe docs are thin.\n\n"
    "## Acceptance criteria\n\n- [ ] 1. The docs name the command\n- [ ] 2. The docs show an example\n"
    "\n## Expected files\n\n- docs.md\n\n## Depends on\n\n- nothing\n"
)
#: The criteria as someone rewrites them while the first attempt runs.
REWRITTEN = STARTED.replace("show an example", "show a diagram")
#: The look that starts the attempt, the look that sees the edit, and three quiet looks after it.
LOOKS_WHILE_RUNNING = 5


class _Issue:
    """Issue #13 as GitHub holds it: the board and the gateway both read this one text."""

    def __init__(self) -> None:
        """Start with the text the first attempt finds."""
        self.body = STARTED
        self.revision = ""

    def card(self) -> BoardIssue:
        """The issue as one look at the board sees it."""
        labels = frozenset({"ready", "type:delivery", "prio:2"})
        return BoardIssue(external_id="13", title="Improve the docs", labels=labels, body=self.body)


class _Gateway:
    """A gateway double over the shared issue, keeping the pull request bodies it is given."""

    def __init__(self, issue: _Issue) -> None:
        """Read the shared issue; no pull request is open yet."""
        self.issue = issue
        self.bodies: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        """The issue's fields as they stand now."""
        return {
            "external_id": external_id,
            "title": "Improve the docs",
            "body": self.issue.body,
            "revision": self.issue.revision,
        }

    def open_pr(self, *, branch: str, body: str, **fields: object) -> str:
        """Keep the body and open the one pull request."""
        del branch, fields
        self.bodies.append(body)
        return "PR-1"

    def find_pr(self, *, branch: str) -> str | None:
        """No pull request is open before this one."""
        del branch
        return None

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        """Keep the latest body."""
        del pr
        self.bodies.append(body)


class _Engine:
    """An engine stand-in: keeps every brief, rewrites the issue at its first, and waits to be let go."""

    def __init__(self, issue: _Issue) -> None:
        """No brief yet; the edit and the release are signalled between threads."""
        self.issue = issue
        self.briefs: list[str] = []
        self.edited = threading.Event()
        self.released = threading.Event()

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Keep the brief; on the first, edit the issue and wait; then commit one change."""
        del task, attempt, budget
        self.briefs.append(mandate)
        if len(self.briefs) == 1:
            self.issue.body, self.issue.revision = REWRITTEN, "2026-12-31T10:00:00Z"
            self.edited.set()
            self.released.wait(timeout=30)
        where = pathlib.Path(workspace)
        (where / "docs.md").write_text(f"Docs, take {len(self.briefs)}.\n")
        _git(where, "add", ".")
        _git(where, "commit", "-m", "docs: Add a page of docs")
        return _git(where, "rev-parse", "HEAD").strip()


class _JudgedRunner(DeliveryRunner):
    """The real runner, keeping every issue body its criteria were judged on."""

    judged: list[str]

    def _criterion_evidence(self, issue: dict[str, object], **fields: Any) -> Any:
        """Keep the body the attempt judges, then judge it as the runner does."""
        self.judged.append(str(issue.get("body") or ""))
        return super()._criterion_evidence(issue, **fields)


class _RetryError(RuntimeError):
    """The first attempt's end as the loop counts it: a failure it retries after a few looks."""

    reason = "timeout"


class _Rig:
    """The loop's fetch, deliver and pause around one issue, one runner and one engine."""

    def __init__(self, tmp_path: pathlib.Path) -> None:
        """Build the runner over a fresh repository; count looks and the edit lines seen at each."""
        self.issue = _Issue()
        self.engine = _Engine(self.issue)
        self.gateway = _Gateway(self.issue)
        self.runner = _JudgedRunner(
            workspace=_repo(tmp_path),
            gateway=cast("Any", self.gateway),
            engine=cast("Any", self.engine),
            engine_budget_s=60,
            verify_commands=("true",),
            worktrees_root=tmp_path / "trees",
        )
        self.runner.judged = []
        self.log = LoopLog(FileLogStore(tmp_path / "log"), "example/docs")
        self.looks = 0
        self.edits_before_look: list[int] = []
        self.first_ended = threading.Event()

    def edit_lines(self) -> list[dict[str, object]]:
        """The ``issue.edited`` lines the log holds so far."""
        return [dict(r.payload) for r in self.log.store.read_all() if r.event_type == "issue.edited"]

    def fetch(self) -> list[BoardIssue]:
        """One look at the board, noting how many edit lines the looks before it wrote."""
        self.edits_before_look.append(len(self.edit_lines()))
        self.looks += 1
        # Once the retry has its brief the story is told: the board shows the
        # issue no more, so a quick second attempt is never followed by a third.
        return [self.issue.card()] if len(self.engine.briefs) < 2 else []

    def deliver(self, card: BoardIssue) -> None:
        """Run the real runner as the hooks do; the first attempt then fails so the loop retries."""
        first = not self.engine.briefs
        try:
            with suppress(DeliveryError):  # the double gateway may stop the run after the PR opens
                self.runner.deliver(external_id=f"GH-{card.external_id}")
        finally:
            self.first_ended.set()
        if first:
            raise _RetryError

    def pause(self, _seconds: float) -> None:
        """Hold each look until the edit landed; after the last running look, let the attempt end.

        From that look until the retry has started, each pause also waits for
        the lanes to end, so the next look sees the first attempt counted as
        failed and starts the retry. Without it a slow end of the first lane
        left every later look seeing a busy lane, and the loop ran out of
        looks before the retry (main red on 31.12, issue #6480).
        """
        self.engine.edited.wait(timeout=30)
        if self.looks == LOOKS_WHILE_RUNNING:
            self.engine.released.set()
            self.first_ended.wait(timeout=30)
        if self.looks >= LOOKS_WHILE_RUNNING and len(self.engine.briefs) < 2:
            _join_lanes()

    def run(self) -> None:
        """Run the loop until the retry has started, then wait for every lane to end."""
        loop = BoardLoop(fetch=self.fetch, deliver=self.deliver, log=self.log, max_concurrent=1)
        loop.run(max_cycles=LOOKS_WHILE_RUNNING + 6, sleep=self.pause, interval_s=60)
        _join_lanes()


def _join_lanes() -> None:
    """Wait for every lane thread the loop started to end."""
    for thread in threading.enumerate():
        if thread.name.startswith("dev-org-lane-") and thread is not threading.current_thread():
            thread.join(timeout=30)


def _criteria(text: str) -> str:
    """The acceptance criteria part of an issue text."""
    return text.split("## Acceptance criteria", 1)[1].split("## Expected files", 1)[0]


def test_a_running_attempt_keeps_its_first_brief_and_criteria(tmp_path: pathlib.Path) -> None:
    """AC1: the engine gets one brief for the first attempt, and its evidence is judged on the first body."""
    rig = _Rig(tmp_path)
    rig.run()

    first_brief = rig.engine.briefs[0]
    assert "show an example" in first_brief
    assert "show a diagram" not in first_brief
    assert rig.runner.judged[0] == STARTED
    assert rig.issue.body == REWRITTEN  # the edit really landed while the engine ran
    assert len(rig.engine.briefs) == 2  # one brief per attempt, never a second one mid-attempt
    first_pr = next(body for body in rig.gateway.bodies if "## Acceptance criteria" in body)
    assert "show an example" in first_pr.split("## Acceptance criteria", 1)[1]


def test_the_look_after_the_edit_writes_one_line_and_three_quiet_looks_none(tmp_path: pathlib.Path) -> None:
    """AC2: one ``issue.edited`` line after the look that saw the edit; three later looks add none."""
    rig = _Rig(tmp_path)
    rig.run()

    # Before looks 1 and 2 nothing; after look 2 (the first to see the edit) one line, still one after 3, 4, 5.
    assert rig.edits_before_look[: LOOKS_WHILE_RUNNING + 1] == [0, 0, 1, 1, 1, 1]
    assert rig.edit_lines() == [
        {
            "change": ["the body"],
            "by": "someone else",
            "next": "attempt 1 goes on with the text it started with",
        }
    ]


def test_the_next_attempt_starts_from_the_edited_body(tmp_path: pathlib.Path) -> None:
    """AC3: the loop's retry hands the engine the rewritten criteria and judges them."""
    rig = _Rig(tmp_path)
    rig.run()

    assert len(rig.engine.briefs) == 2
    assert _criteria(REWRITTEN) in rig.engine.briefs[1]
    assert "show an example" not in rig.engine.briefs[1]
    assert rig.runner.judged[-1] == REWRITTEN
