"""What the board loop remembers during a run, and what each value starts as (issue #3116).

The class here is mixed into :class:`BoardLoop`, whose ``__init__`` calls
:meth:`RunState._start_run_state` once. Every value is made anew there, so two
loops never share one. What the caller hands in stays in ``loop.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop.bounded_step import BoundedStep
from dev_org.core.board.loop.board_loop.hub_pause import DiskPause
from dev_org.core.board.loop.board_loop.label_writes import PendingLabelWrites
from dev_org.core.board.loop.board_loop.look_pause import LookPause
from dev_org.core.board.loop.board_loop.provider_pause import ProviderPause
from dev_org.core.board.loop.board_loop.without_pr import DeliveredPrs
from dev_org.core.board.loop.loop_cycle import SplitCadence
from dev_org.core.merge.gate.stuck_pr import StuckHandbacks
from dev_org.core.observe.flow.flow.owner_blocker import owner_blocker
from dev_org.core.observe.flow.flow.ready_top_blocker import no_relief_reason
from dev_org.core.observe.flow.flow.top_blocker import top_blocker
from dev_org.core.observe.watch.idle_watch.idle import IdleWatch
from dev_org.model.backlog.decision_hold import read_statuses

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable

    from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes
    from dev_org.model.board.board import AttemptText, BoardIssue
    from dev_org.model.results.same_check_failure import AttemptEnd


class RunState:
    """The board loop's memory of one run, mixed into :class:`BoardLoop`."""

    _clock: Callable[[], float]  # set by BoardLoop before it calls _start_run_state

    def _start_run_state(self) -> None:
        """Set every value the loop remembers during a run to its start."""
        self._start_lane_state()
        self._start_look_state()
        self._start_failure_state()
        self._start_stop_state()

    def _start_lane_state(self) -> None:
        """No delivery is in flight, and no issue has been started."""
        #: Issues this run has already started; they are never re-picked.
        self._started: set[str] = set()
        #: The issues whose deliveries this run started, in step with
        #: ``_running_files``: the loop's best account of what is in flight.
        self._running_issues: list[int] = []
        #: Declared files of the started deliveries, one frozenset per issue.
        #: The selection skips candidates whose expected files overlap one of
        #: these, so two deliveries never touch the same file concurrently
        #: (issue #335, interference gate).
        self._running_files: list[frozenset[str]] = []
        #: The live lanes: lane name -> the worker thread running that in-flight
        #: delivery (t-GH-463, DEL-R15). A delivery starts on a free lane and
        #: stays there until it finishes, so at most ``max_concurrent`` deliveries
        #: run at once. The lane names arrive on ``loop.picked``/``loop.delivered``.
        self._threads: dict[str, threading.Thread] = {}
        #: Lane name -> the issue that lane is delivering (t-GH-878). A graceful
        #: restart asks ``writing_code`` about each in-flight lane, so the
        #: loop can tell a delivery still writing code from one that only has its
        #: checks or its push left, and name what it waits for on the trace.
        self._lane_issues: dict[str, BoardIssue] = {}
        #: The engine of each running lane (issue #2498).
        self._lane_engines: dict[str, str] = {}
        #: When each lane freed, until a pick fills it (issue #2542).
        self._freed_at: dict[str, float] = {}

    def _start_look_state(self) -> None:
        """No look at the board has been taken yet."""
        #: How many selection rounds the run has had.
        self._round = 0
        #: When the last look at the board began (issue #2542).
        self._last_look = self._clock()
        #: The open-board peers of the last look, reused to fill more lanes.
        self._last_peers: list[BoardIssue] = []
        #: The last look's copy of the engine lanes, asking each gate once (issue #4053).
        self._look_lanes: EngineLanes | None = None
        #: When each red or conflicted pull request was handed back below the limit (issue #6280).
        self._stuck_handbacks = StuckHandbacks(self._clock)
        #: The idle spell of free lanes beside waiting ready issues (issue #3613).
        self._idle = IdleWatch(
            top_blocker=top_blocker,
            # Why the flow watch will not mark that blocker ready, named on flow.idle (issue #3889).
            # A blocker under a decision not yet accepted is named owner-decision (issue #3943).
            no_relief=lambda top: no_relief_reason(
                top, self._last_peers, read_statuses(Path.cwd() / "decisions")
            ),
            # A blocker only the owner can lift is named for Needs you (issue #3990).
            owner_blocker=owner_blocker,
        )
        #: The last look's board when it picked nothing.
        self._empty_look: list[BoardIssue] | None = None
        #: The issues whose pull requests the upkeep reads (issue #2542).
        self._sent_back_board: list[BoardIssue] | None = None
        #: True once ``run`` has an upkeep beside its looks.
        self._upkeep_reads_sent_back = False
        #: When the last merge pass began, so a long upkeep runs one between its steps (issue #3977).
        self._last_merge: float | None = None
        #: When the slow split proposal is due again (t-GH-1070).
        self._split_cadence = SplitCadence(self._clock)
        #: The split proposal's bounded run, so a cut-short one is not started twice (issue #3174).
        self._split_step = BoundedStep()
        #: The selection round at which each open issue was first seen. The
        #: gap grows with every round the issue waits and is handed to the
        #: selection as its age, so a long-waiting issue is not starved
        #: (issue #335 AC5, ADR-DEV-023: anti-starvation aging).
        self._first_seen: dict[str, int] = {}
        #: What each attempt started with, so a later edit is noticed once
        #: without changing the attempt's text (BOARD-R42).
        self._attempt_text: dict[str, AttemptText] = {}
        #: Issues whose edit line was already written: one line each.
        self._reported_edits: set[str] = set()

    def _start_failure_state(self) -> None:
        """No delivery has failed, and nothing is paused."""
        #: The pause a provider refusing credit or a key opens (DEL-R20, issue #5443).
        self.provider_pause = ProviderPause()
        #: The pause a full disk opens, one per shortage (DEL-R50, issue #5465).
        self._disk_pause = DiskPause(self._clock)
        #: The pause a failed look opens, until one goes through (DEL-R47, issue #5677).
        self._look_pause = LookPause(self._clock)
        #: How many times each issue's delivery has failed this run (t-GH-752):
        #: the count decides whether a transient failure still gets its one
        #: retry, and how many attempts the ``loop.parked`` event names.
        self._failed_attempts: dict[str, int] = {}
        #: The failure reason codes of each issue's failed deliveries this run
        #: (t-GH-752), for the ``loop.parked`` event's ``reasons``.
        self._failure_reasons: dict[str, list[str]] = {}
        #: The selection round at which a retried issue may be picked again
        #: (t-GH-752): while the current round is before it, the issue stays
        #: out of the candidates, so the retry waits a few looks.
        self._retry_at: dict[str, int] = {}
        #: The label writes that failed, tried again at every look; each holds its issue (issue #5738).
        self.label_writes = PendingLabelWrites()
        #: How each issue's last delivery this run ended, and the pull request
        #: it waits for while that one is open (issue #5186).
        self._delivered = DeliveredPrs()
        #: Deliveries that failed in a row on each engine (t-GH-754): the count
        #: that, at ``ENGINE_UNHEALTHY_AFTER``, stops new deliveries on that
        #: engine. One delivery that succeeds resets the count, so it stays a
        #: streak and a single answered issue breaks it.
        self._engine_streak: dict[str, int] = {}
        #: The monotonic time after which each unhealthy engine may be started
        #: on its own again (t-GH-754), even without a successful probe: the
        #: engines land in here keyed by name, at ``now + ENGINE_RECOVERY_S``
        #: when the streak reached the stop. Missing keys mean the engine is
        #: healthy or already recovered.
        self._engine_resumes_at: dict[str, float] = {}
        #: How many deliveries failed the local checks with each failing test
        #: (t-GH-846): the count that, at ``CHECKS_BROKEN_AFTER``, pauses
        #: the loop with ``checks_broken``. Keyed by test name so two broken
        #: tests are told apart; a delivery that names a different or no test
        #: clears the streak, so it stays a run of the same test back to back.
        self._checks_streak: dict[str, int] = {}
        #: The external id of the last issue that failed the local checks with
        #: each test (t-GH-846): the pause needs two *different* issues in a
        #: row (DEL-R64), so the same issue retried after its own failure is
        #: not counted a second time.
        self._checks_last_issue: dict[str, str] = {}
        #: The issues counted in the running checks streak, in order (issue #4791):
        #: each gets its failed attempt back when the streak pauses the loop.
        self._checks_streak_issues: list[str] = []
        #: How the latest deliveries in a row failed their local checks, oldest
        #: first: ``same_check_failure`` reads the shared fault in it (issue #5601).
        self._checks_ends: list[AttemptEnd] = []
        #: The monotonic time after which a checks-broken pause lifts on its
        #: own (t-GH-846), or None while the loop is not paused on broken
        #: checks. Set to ``now + CHECKS_BROKEN_RECOVERY_S`` when two issues
        #: failed the local checks with the same test; while set, the loop
        #: starts no new delivery until the time passes or a fresh run starts.
        self._checks_paused_until: float | None = None
        #: The failing test that holds the checks-broken pause now, when there
        #: is one (t-GH-846): named on the ``loop.paused`` event and in the
        #: skips written while paused, so the stop says what is broken.
        self._checks_blocking_test: str | None = None

    def _start_stop_state(self) -> None:
        """Nobody has asked the loop to stop."""
        #: True once somebody in this process asked for a stop (issue #225).
        self._stop_requested = False
        #: The author a pending loop-wide stop names, memorised the first time
        #: the callable names one so two reads of the request do not disagree
        #: (t-GH-828). None while no cross-process stop is pending.
        self._remote_author: str | None = None
        #: True while a draining loop hands its lanes to a fresh one (issue #2495).
        self._handing_off = False


__all__ = ["RunState"]
