"""The idle grooming the ``work`` loop runs: the step itself, on a board it is handed."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from dev_org.core.plan.groom.groom_door import FailedProposals, close_repeats, file_guide_trims
from dev_org.core.plan.groom.guide_trim import TrimBoard
from dev_org.core.plan.groom.repeated_issue import RepeatBoard
from dev_org.entries.commands.work.groom_apply import (
    StandingBoard,
    WholeBoard,
    holder,
    standing_applier,
    whole_keeper,
)
from dev_org.foundation.archive.backlog.join_small import JoinBoard, join_small_issues
from dev_org.service.delivery import engine_choice
from dev_org.service.loop import service

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.core.plan.groom.groom_door import BoardIssue, GroomNeed
    from dev_org.core.plan.groom.stopped_groom import ReadStopped, WriteStopped
    from dev_org.model.slices.released_split import KeptPartial


class GroomedBoard(StandingBoard, WholeBoard, TrimBoard, RepeatBoard, JoinBoard, Protocol):
    """Every board operation the idle groom step and the parts handed to it use."""

    def add_issue_comment(self, external_id: str, body: str) -> None:
        """Write one comment on the issue."""
        ...

    def remove_issue_label(self, external_id: str, label: str) -> None:
        """Take one label off the issue."""
        ...


@dataclass(frozen=True)
class GroomParts:
    """The ready-made parts of the idle groom step, handed in by the command line (issue #3322).

    ``proposer`` builds the engine-backed proposal writer on a board.
    ``timed_holds`` reads the flow watch's holds from a journal.
    ``kept_partial`` and ``stopped`` build the kept-partial opener and the
    stopped-issue reader and writer on a board opened lazily, in a checkout.
    The command knows only these shapes, never the adapters behind them.
    """

    proposer: Callable[[GroomedBoard], Callable[[GroomNeed], bool]]
    timed_holds: Callable[[Path], Callable[[BoardIssue], bool]]
    kept_partial: Callable[[Callable[[], GroomedBoard], Path], KeptPartial]
    stopped: Callable[[Callable[[], GroomedBoard], Path, str], tuple[ReadStopped, WriteStopped]]


def idle_groom_step(
    repo: str, open_board: Callable[[str], GroomedBoard], parts: GroomParts
) -> Callable[[GroomNeed], bool]:
    """The loop's idle groom step: Claude Code writes the proposal on GitHub.

    The board is opened at the first proposal, not at start, so a missing
    credential is journaled as ``backlog.groom_failed`` rather than
    stopping the loop. The caller opens the board and the command line builds ``parts``
    (ADR-DEV-012); the core only knows the callable.
    """
    proposer: list[Callable[[GroomNeed], bool]] = []

    def propose(need: GroomNeed) -> bool:
        if not proposer:
            proposer.append(parts.proposer(open_board(repo)))
        return proposer[0](need)

    propose.apply = standing_applier(lambda: open_board(repo))  # type: ignore[attr-defined]
    # Two failed proposals hold the issue (issue #3534), counted from the journal (issue #4941).
    held, trace = holder(lambda: open_board(repo)), service.CONFIG_DIR / "follow.jsonl"
    propose.failures = FailedProposals.from_trace(trace, held, parts.timed_holds(trace))  # type: ignore[attr-defined]
    # One part that takes every criterion of a fitting issue keeps it whole (issue #4495).
    propose.keep_whole = whole_keeper(lambda: open_board(repo))  # type: ignore[attr-defined]
    # A guide that alone keeps a ready issue waiting gets one trim issue (issue #3845).
    propose.trim = lambda issues, emit: file_guide_trims(issues, open_board(repo), emit)  # type: ignore[attr-defined]
    # A newer issue that repeats an older one under its epic is closed (issue #4083).
    propose.repeats = lambda issues, emit: close_repeats(issues, open_board(repo), emit)  # type: ignore[attr-defined]
    # Two or three small ready issues of one module become one delivery (issue #5775).
    propose.joins = lambda issues, emit: join_small_issues(issues, open_board(repo), emit)  # type: ignore[attr-defined]
    # A kept partial whose named tests pass on main opens as a PR, not a split (issue #3927).
    propose.kept = parts.kept_partial(lambda: open_board(repo), Path.cwd())  # type: ignore[attr-defined]
    # A stopped issue goes back to the groomer, not to the owner (issue #4109), for one
    # last round on the strongest engine before it is set aside (issue #4496).
    stopped = parts.stopped(lambda: open_board(repo), Path.cwd(), engine_choice.strongest_label())
    propose.read_stopped, propose.write_stopped = stopped  # type: ignore[attr-defined]
    return propose
