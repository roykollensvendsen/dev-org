"""The loop's run state and its stop marker: start, stop, and stop requests.

This is the loop-control module of the module map (issue #1040, slice S3).
It owns the durable run state ``start`` and ``stop`` set, and the shared
``loop-stop`` marker a running loop polls at each cycle boundary. The
service imports these; a test patches ``STOP_MARKER`` here, its one home.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import signal
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_lock, stop_request
from dev_org.foundation.state import forms, generations
from dev_org.model.machines import hub_checks
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import cli_errors
from dev_org.service.loop.loop_control import checks_pause, refusal_pause

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterator, Sequence

    from dev_org.core.board.loop.board_loop import BoardLoop
    from dev_org.model.board.board import BoardIssue

#: The loop-wide graceful-stop marker: `dev-org interrupt` writes it, and a
#: running `dev-org work --loop` polls it at each cycle boundary so a separate
#: process can ask the loop to stop between cycles (issue #225). The marker
#: lives in the shared state folder of DEL-R28, not the config folder: a stop
#: requested by any generation is seen by the loop of another, so each can stop
#: the other's loop (GEN-R37).
STOP_MARKER = forms.loop_stop_path()


def _loop_stop_marker() -> Callable[[], str | None]:
    """Return who asked for a loop-wide stop, or None when none is pending.

    The marker (``STATE_DIR/loop-stop`` of DEL-R28) is a durable one-line JSON
    request naming its author (t-GH-828). A request is pending when the marker
    exists; its author is the ``by`` value. An empty or legacy marker still
    signals a pending request but its author is unknown and is reported as
    ``author unknown``, so a stop no one can name stops the loop exactly as
    before. The marker is consumed by the loop when it handles the request, so
    one request stops the loop once and a later, intentional start (blue/green
    take-over) is not stopped by a stale marker.
    """
    return _marker_author_caller(STOP_MARKER)


def _marker_author_caller(marker: pathlib.Path) -> Callable[[], str | None]:
    """Bind the author read to one marker path for a loop.

    The cross-process ``stop_requested`` surface (ADR-DEV-012) is a callable
    the loop polls at each cycle boundary. It returns the author who asked,
    or None when no stop is pending, so the loop knows both that it must stop
    and who asked (t-GH-828).
    """

    def read_author() -> str | None:
        """The author the marker names, or None when no request is pending."""
        if not marker.exists():
            return None
        try:
            text = marker.read_text(encoding="utf-8")
        except OSError:
            return "author unknown"
        _SEEN_REQUEST.clear()
        _SEEN_REQUEST.update(stop_request.requester(text))
        if _SEEN_REQUEST.get("asker") == stop_request.TEST:
            return stop_request.TEST  # a test's request never reads as its command (LOG-R26)
        if not text.strip():
            return "author unknown"
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return "author unknown"
        by = data.get("by") if isinstance(data, dict) else None
        return by if isinstance(by, str) and by else "author unknown"

    return read_author


#: The last stop request this process's loop read, kept so ``loop.stopped`` can
#: still name who asked after a drain took the marker away (LOG-R26).
_SEEN_REQUEST: dict[str, object] = {}


def stop_requester() -> dict[str, object]:
    """Who asked the loop to stop: the marker's author, or the last one the loop read.

    A marker that names nobody, or no request at all, reads as ``unknown``,
    never as the operator (DEL-R48).
    """
    try:
        return stop_request.requester(STOP_MARKER.read_text(encoding="utf-8"))
    except OSError:
        return dict(_SEEN_REQUEST) or stop_request.requester("")


def _consume_stop_marker() -> None:
    """Acknowledge a loop-wide stop request by removing its marker.

    Best-effort: a failure to remove the marker never fails the loop; the
    request is considered handled when the loop has stopped at its boundary.
    """
    with contextlib.suppress(OSError):
        STOP_MARKER.unlink()


@contextlib.contextmanager
def holding_loop_lock() -> Iterator[None]:
    """Name this process and its version in the loop lock while the loop runs (GEN-R36).

    ``dev-org start`` of another generation reads the lock and refuses. The
    lock is removed at the end only while it still names this process, so an
    old loop that finishes its attempts leaves the new loop's lock in place.
    """
    loop_lock.write(generations.program_version())
    try:
        yield
    finally:
        loop_lock.clear()


def _install_loop_stop_signals(loop: BoardLoop) -> None:
    """Route SIGINT/SIGTERM to a graceful loop stop instead of an abrupt abort.

    The default SIGINT handler raises KeyboardInterrupt through the loop, which
    would cut an active delivery mid-run. This handler only records the request;
    ``BoardLoop.run`` then stops at the next cycle boundary, so a delivery that
    is running is allowed to finish first (issue #225). It only
    installs the handlers when signals can be configured for this process (not,
    for example, when running as a thread), so a test or embedded caller is not
    broken.
    """

    def stop(_signum: int, _frame: object) -> None:
        loop.request_stop()

    try:
        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)
    except ValueError:
        # signal() raises ValueError when the call must run in the main thread
        # (a threaded caller); the loop still honors a marker-based stop.
        return


#: The loop's durable run-state: whether the loop is ``running`` or ``stopped``
#: since a moment. ``start`` and ``stop`` read and set it, and a look honors
#: it. A missing file means ``running``, so a fresh install is not stopped.
_RUN_STATE_FILE = "loop-state.json"


def _loop_run_state(state_dir: pathlib.Path | None = None) -> tuple[str, str | None]:
    """The loop's run-state and when it last changed, as ``(state, since_iso)``.

    ``state`` is ``"running"`` or ``"stopped"`` (CLI-R26). The file lives in
    the same state folder the looks keep their attempts in, so under the seams
    of GEN-R44 a test owns it. A missing or unreadable file means ``running``
    at no remembered moment, so a fresh install is never stopped.
    """
    directory = state_dir or forms.state_dir()
    path = directory / _RUN_STATE_FILE
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return "running", None
    state = str(parsed.get("state") or "running")
    since = parsed.get("since")
    return (state, since if isinstance(since, str) else None)


def _set_loop_run_state(state_state: str, state_dir: pathlib.Path | None = None) -> tuple[str, str]:
    """Set the loop's run-state and say when; returns it for reporting.

    Same storage as :func:`_loop_run_state`. The time is the wall-clock at
    the change, so the report names when the operator asked (CLI-R26's
    ``loop stopped at <time>``, CLI-R37's ``stopped by you at <time>``).
    """
    directory = state_dir or forms.state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    since = datetime.now(UTC).isoformat()
    parsed = {"state": state_state, "since": since}
    (directory / _RUN_STATE_FILE).write_text(
        json.dumps(parsed, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8"
    )
    return state_state, since


class StoppedHold:
    """Hold a loop step back while the stored run state says ``stopped`` (issue #3543).

    ``dev-org stop`` promises that nothing new starts and nothing merges. The
    marker stops a running loop only once, and a loop the night watch starts
    again never sees it, so each guarded step reads the stored state itself.
    The first held step journals ``loop.held_stopped`` once; the hold is noted
    again only after a ``dev-org start`` let the steps run in between.
    """

    def __init__(
        self, on_event: Callable[[str, dict[str, object]], None], state_dir: pathlib.Path | None = None
    ) -> None:
        """Journal to ``on_event``; read the run state from ``state_dir``, or the shared folder."""
        self._on_event = on_event
        self._state_dir = state_dir
        self._noted = False

    def stopped(self) -> bool:
        """Whether the stored run state is ``stopped``; journals the hold once."""
        if _loop_run_state(self._state_dir)[0] != "stopped":
            self._noted = False
            return False
        if not self._noted:
            self._noted = True
            self._on_event(
                "loop.held_stopped",
                {"reason": "the loop is stopped; merging and picking wait for dev-org start"},
            )
        return True

    def merging(self, step: Callable[[], object]) -> Callable[[], object]:
        """The merge step, which runs nothing and arms nothing while stopped."""

        def guarded() -> object:
            if self.stopped():
                return "merge skipped: the loop is stopped; dev-org start resumes merging"
            return step()

        return guarded

    def picking(self, fetch: Callable[[], list[BoardIssue]]) -> Callable[[], list[BoardIssue]]:
        """The board read, which offers no issue while stopped, so nothing new starts."""

        def guarded() -> list[BoardIssue]:
            return [] if self.stopped() else fetch()

        return guarded


def start_loop(args: argparse.Namespace) -> int:
    """``dev-org start``: take the loop to running and report it (CLI-R26).

    Returns at once and reports the state that now holds. Asking for a state
    that already holds changes nothing (the durable state is already running)
    and exits 0 (DEL-R9). The durable run-state lives in the same state folder
    the looks use, so a later look honors it through the seams of GEN-R44.

    The hub is checked as the loop checks it before an attempt (DEL-R33,
    issue #3547); ``--force`` starts the loop even on a hub that lacks one.
    A second project in the settings is refused even with ``--force``
    (DEL-R9, issue #6452): ``--force`` waives what the hub lacks, not a rule.
    """
    _refuse_a_second_project()
    state, since = _loop_run_state()
    if not getattr(args, "force", False) and _refused_start(state):
        return 1
    if _checks_still_broken():
        return 1
    lifted = _lift_refusal_pause()
    if lifted is False:
        return 1
    if state == "running" and since is not None:
        if lifted:
            return 0

        print("dev-org start: the loop is already running")  # noqa: T201
        return 0
    _set_loop_run_state("running")
    print("dev-org start: the loop is running")  # noqa: T201
    return 0


#: The command that starts the loop on a hub the checks refuse (issue #3547).
START_ANYWAY = "dev-org start --force"


def missing_on_the_hub() -> hub_checks.Check | None:
    """What the hub lacks now, asked at each look of the loop (DEL-R49, issue #5247).

    ``start`` asks ``first_missing_for_the_loop`` too, so the two never disagree.
    """
    return hub_checks.first_missing_for_the_loop(hub_facts.read())


def missing_named(name: str) -> hub_checks.Check | None:
    """The hub check an attempt was refused on, while the hub still lacks it (DEL-R49, issue #5847)."""
    return hub_checks.missing_named(hub_facts.read(), name)


def _checks_still_broken() -> bool:
    """Run a broken-checks pause's check on main; say on one line when it still fails (issue #5601).

    The loop resumes only once the check passes there (DEL-R64, DEL-R9).
    """
    failure = checks_pause.lift_after_main_checks(checks_pause.ChecksPauseFile())
    if failure is None:
        return False
    sys.stdout.write(f"dev-org start: the loop stays paused on broken checks; {failure}\n")
    return True


def _lift_refusal_pause() -> bool | None:
    """Lift a running loop's pause for a provider refusal, saying so on one line (issue #5693).

    True when it was lifted, False when a reset time still to come holds it,
    and None when no running loop is paused that way.
    """
    answer = refusal_pause.answer_start(refusal_pause.RefusalPauseFile())
    if answer is None:
        return None
    sys.stdout.write(f"dev-org start: {answer.says}\n")
    return answer.lifted


def _refuse_a_second_project() -> None:
    """Raise the ``start`` refusal when the settings name more than one project (DEL-R9, issue #6452)."""
    check = hub_checks.check_project(hub_facts.read())
    if check.state != "MISSING":
        return
    message = "dev-org start: the loop was not started, since the settings name more than one project"
    raise cli_errors.wrong_state(message, why=check.found, next_step=check.fix)


def _refused_start(state: str) -> bool:
    """Say on one line why ``start`` refuses, if it does; the run state is left as it was."""
    missing = hub_checks.first_missing_for_the_loop(hub_facts.read())
    if missing is None:
        return False
    fix = missing.fix or "run dev-org doctor"
    reason = hub_checks.refusal_reason(missing)
    sys.stdout.write(
        f"dev-org start: the hub lacks {reason}; {fix}; the loop stays {state}; "
        f"to start it anyway: {START_ANYWAY}\n"
    )
    return True


def stop_loop(args: argparse.Namespace, *, by: str = "dev-org stop") -> int:
    """``dev-org stop``: take the loop to stopped and report it (CLI-R26).

    Returns at once and reports the state that now holds. Asking for the
    stopped state when it already holds changes nothing and exits 0 (DEL-R9).
    From the moment ``stop`` is asked the loop is stopped (CLI-R26): a look
    at the board starts nothing new and merges nothing, while an attempt
    already running runs on to its end. The shared ``loop-stop`` marker is
    also written, so a ``work --loop`` of any generation running in the
    foreground obeys the stop at its next boundary too (DEL-R28). ``by`` names
    the program that asks, so the marker says who (DEL-R48).
    """
    del args
    state, _ = _loop_run_state()
    if state == "stopped":
        print("dev-org stop: the loop is already stopped")  # noqa: T201
        return 0
    _set_loop_run_state("stopped")
    _consume_loop_stop_request()
    write_loop_stop_request(by)
    print("dev-org stop: the loop is stopped; nothing new starts and nothing merges")  # noqa: T201
    print("  an attempt already running runs on to its pull request or its end")  # noqa: T201
    print("  dev-org start")  # noqa: T201
    return 0


def show_stop_loop(running: Sequence[str]) -> int:
    """``dev-org stop --dry-run``: say whether the loop would stop and what runs on (CLI-R4).

    It reads the run state as :func:`stop_loop` does and writes neither that
    nor the marker. ``running`` names each attempt running now; the caller
    reads them, so loop control never reaches into the attempts.
    """
    state, _ = _loop_run_state()
    if state == "stopped":
        first = "the loop is already stopped; a stop would change nothing"
    else:
        first = "would stop the loop; nothing new would start and nothing would merge"
    lines = [f"  {name} would run on to its pull request or its end" for name in running]
    sys.stdout.write("\n".join([first, *(lines or ["  no attempt is running"])]) + "\n")
    return 0


def write_loop_stop_request(by: str = "dev-org stop") -> None:
    """Write the shared ``loop-stop`` marker naming its author, best-effort (DEL-R28).

    The program ``by`` writes a one-line JSON object that names it and who
    asked, so a loop that stops on the marker can say who (t-GH-828, DEL-R48);
    a marker that cannot be written still cannot stop anything, so the failure
    is swallowed.
    """
    with contextlib.suppress(OSError):
        _write_stop_marker(by)


def _write_stop_marker(by: str) -> dict[str, object]:
    """Write the one-line author marker for a loop-wide stop (t-GH-828).

    The loop reads the marker's ``by`` so ``loop.stopping`` can name who asked,
    and its ``asker`` (the operator, a test or the program) so ``loop.stopped``
    can (LOG-R26); the process id, its parent's command, the working directory, and the time
    capture who ran the command, so a stop that once looked like an engine death
    is traced to its own command. Returns the payload so a test or entry can
    inspect it. May raise OSError; callers decide whether to swallow it.
    """
    # A request written while a test runs names the test as its asker, and
    # keeps the command in ``by``, so its stop is never the operator's (LOG-R26).
    payload = {
        **stop_request.request_record(by),
        "ppid_cmd": _parent_command(),
        "cwd": str(pathlib.Path.cwd()),
    }
    STOP_MARKER.parent.mkdir(parents=True, exist_ok=True)
    STOP_MARKER.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    return payload


def _parent_command() -> str | None:
    """The command of the requesting process's parent, best-effort.

    ``/proc/<ppid>/comm`` names the parent's command on Linux when readable, so
    the marker records whether the stay came from the operator's shell, a
    delivery folder, or something else. Unreadable elsewhere yields None.
    """
    ppid = os.getppid()
    try:
        return pathlib.Path(f"/proc/{ppid}/comm").read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _consume_loop_stop_request() -> None:
    """Remove the loop-stop marker, best-effort (DEL-R28)."""
    with contextlib.suppress(OSError):
        STOP_MARKER.unlink()


__all__ = [
    "STOP_MARKER",
    "StoppedHold",
    "holding_loop_lock",
    "show_stop_loop",
    "start_loop",
    "stop_loop",
    "stop_requester",
    "write_loop_stop_request",
]
