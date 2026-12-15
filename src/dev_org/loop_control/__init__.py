"""The loop's switches: run state, stop marker, engine update, drain and restart.

``dev-org start`` and ``dev-org stop`` set the loop's durable run state; the
shared ``loop-stop`` marker carries a loop-wide stop request between
processes (DEL-R28); ``dev-org update`` upgrades the engine only while
stopped; and ``dev-org restart`` stops, drains and starts again (CLI-R47).
These moved here from the service with no change in behaviour (issue #1040).
What counts as a live engine session is read by the service, which owns the
process table and the attempts folder, and is passed in as a callable.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import shutil
import subprocess
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import cli_shell, settings
from dev_org.state import forms

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable


#: The loop-wide graceful-stop marker: `dev-org interrupt` writes it, and a
#: running `dev-org work --loop` polls it at each cycle boundary so a separate
#: process can ask the loop to stop between cycles (issue #225). The marker
#: lives in the shared state folder of DEL-R28, not the config folder: a stop
#: requested by any generation is seen by the loop of another, so each can stop
#: the other's loop (GEN-R37).
STOP_MARKER = forms.loop_stop_path()


# -- the loop-wide stop marker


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
        if not text.strip():
            return "author unknown"
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return "author unknown"
        by = data.get("by") if isinstance(data, dict) else None
        return by if isinstance(by, str) and by else "author unknown"

    return read_author


def _consume_stop_marker() -> None:
    """Acknowledge a loop-wide stop request by removing its marker.

    Best-effort: a failure to remove the marker never fails the loop; the
    request is considered handled when the loop has stopped at its boundary.
    """
    with contextlib.suppress(OSError):
        STOP_MARKER.unlink()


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


def start_loop(args: argparse.Namespace) -> int:
    """``dev-org start``: take the loop to running and report it (CLI-R26).

    Returns at once and reports the state that now holds. Asking for a state
    that already holds changes nothing (the durable state is already running)
    and exits 0 (DEL-R9). The durable run-state lives in the same state folder
    the looks use, so a later look honors it through the seams of GEN-R44.
    """
    del args
    state, since = _loop_run_state()
    if state == "running" and since is not None:
        print("dev-org start: the loop is already running")  # noqa: T201
        return 0
    _set_loop_run_state("running")
    print("dev-org start: the loop is running")  # noqa: T201
    return 0


def stop_loop(args: argparse.Namespace) -> int:
    """``dev-org stop``: take the loop to stopped and report it (CLI-R26).

    Returns at once and reports the state that now holds. Asking for the
    stopped state when it already holds changes nothing and exits 0 (DEL-R9).
    From the moment ``stop`` is asked the loop is stopped (CLI-R26): a look
    at the board starts nothing new and merges nothing, while an attempt
    already running runs on to its end. The shared ``loop-stop`` marker is
    also written, so a ``work --loop`` of any generation running in the
    foreground obeys the stop at its next boundary too (DEL-R28).
    """
    del args
    state, _ = _loop_run_state()
    if state == "stopped":
        print("dev-org stop: the loop is already stopped")  # noqa: T201
        return 0
    _set_loop_run_state("stopped")
    _consume_loop_stop_request()
    write_loop_stop_request()
    print("dev-org stop: the loop is stopped; nothing new starts and nothing merges")  # noqa: T201
    print("  an attempt already running runs on to its pull request or its end")  # noqa: T201
    print("  dev-org start")  # noqa: T201
    return 0


def write_loop_stop_request() -> None:
    """Write the shared ``loop-stop`` marker naming its author, best-effort (DEL-R28).

    ``dev-org stop`` writes a one-line JSON object whose ``by`` names it, so a
    loop that stops on the marker can say who asked (t-GH-828); a marker that
    cannot be written still cannot stop anything, so the failure is swallowed.
    """
    with contextlib.suppress(OSError):
        _write_stop_marker("dev-org stop")


def _write_stop_marker(by: str) -> dict[str, object]:
    """Write the one-line author marker for a loop-wide stop (t-GH-828).

    The loop reads the marker's ``by`` so ``loop.stopping`` can name who asked;
    the process id, its parent's command, the working directory, and the time
    capture who ran the command, so a stop that once looked like an engine death
    is traced to its own command. Returns the payload so a test or entry can
    inspect it. May raise OSError; callers decide whether to swallow it.
    """
    payload = {
        "by": by,
        "pid": os.getpid(),
        "ppid_cmd": _parent_command(),
        "cwd": str(pathlib.Path.cwd()),
        "at": datetime.now(UTC).isoformat(),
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


#: The default OpenCode version ``dev-org update`` upgrades to, and the
#: ``--version`` that pins or rolls back to a named version. The engine is
#: upgraded only while dev-org is stopped, so an upgrade never lands under a
#: running delivery (CLI-R47).
_UPDATE_DEFAULT_TARGET = "latest"


def _journal_restart_step(step: str, detail: str) -> None:
    """Append one seen step of a stop/update/start to the follow trace.

    Best-effort, like every trace write: a journal that cannot be written
    never fails the phase it records (the phase already happened). The record
    arrives on the same timeline ``dev-org follow`` reads, so a restarted
    night is observable, and it is shaped like the delivery events so the
    work view assigns it no task.
    """
    trace = settings.CONFIG_DIR / "follow.jsonl"
    try:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "event_type": f"restart.{step}",
                        "task_id": "",
                        "source": "dev-org-restart",
                        "occurred_at": datetime.now(UTC).isoformat(),
                        "payload": {"detail": detail},
                    }
                )
                + "\n"
            )
    except OSError:
        return


def update_engine(args: argparse.Namespace, *, live_sessions: Callable[[], int]) -> int:
    """``dev-org update``: show or apply an OpenCode upgrade, only while stopped.

    Refuses with a clear message while any dev-org engine session is live
    (``stop first: N sessions running``) and exits 1, changing nothing. Once
    stopped it shows the current OpenCode version and what it would upgrade
    to, and — with ``--apply`` — runs ``opencode upgrade <target>`` (the
    default ``latest``, or the pinned ``--version``), then verifies the new
    version with ``opencode --version``. Without ``--apply`` it only reports,
    so a documented run and a careless invocation never actually upgrade the
    engine (the same safety the ``--dry-run`` the administration table
    mandates gives every other command). A failed upgrade exits 1 and changes
    nothing else. It never touches, kills, or restarts the operator's own
    interactive session.
    """
    target = str(getattr(args, "version", None) or _UPDATE_DEFAULT_TARGET).strip()
    live = live_sessions()
    if live > 0:
        message = f"stop first: {live} session(s) running"
        raise cli_shell.wrong_state(
            message,
            why="an upgrade cannot land under a live delivery engine",
            next_step="dev-org stop && dev-org update",
        )
    engine = shutil.which("opencode")
    if engine is None:
        message = "opencode is not installed (nothing to upgrade)"
        raise cli_shell.failed(
            message,
            next_step="install the opencode engine, then dev-org update",
        )
    before = _opencode_version(engine)
    if not getattr(args, "apply", False):
        print(f"dev-org update: opencode is {before}; would upgrade to {target} (--apply to do it)")  # noqa: T201
        return 0
    print(f"dev-org update: upgrading opencode to {target} (was {before})")  # noqa: T201
    try:
        done = subprocess.run(  # noqa: S603 - opencode with our own literal arguments
            [engine, "upgrade", target], capture_output=True, text=True, check=False, timeout=600
        )
    except OSError as error:
        message = f"opencode upgrade could not run: {error}"
        raise cli_shell.failed(message) from None
    except subprocess.TimeoutExpired as error:
        message = f"opencode upgrade ran past its bound: {error}"
        raise cli_shell.failed(message) from None
    _journal_restart_step("update", f"upgraded opencode to {target}")
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip().splitlines()
        message = f"opencode upgrade failed (exit {done.returncode})"
        raise cli_shell.failed(
            message,
            why=detail[-1] if detail else "the upgrade returned a non-zero exit",
            next_step="dev-org doctor",
        )
    after = _opencode_version(engine)
    print(f"dev-org update: verified opencode {after}")  # noqa: T201
    return 0


def _opencode_version(engine: str) -> str:
    """The installed opencode version, or ``unknown`` when it cannot be read.

    Best-effort: an engine whose version the program cannot read is reported
    as ``unknown``, never a failure — the downgrade/upgrade decision needs the
    upgrade's own exit, not a read the command already did.
    """
    try:
        probe = subprocess.run(  # noqa: S603 - opencode with our own literal arguments
            [engine, "--version"], capture_output=True, text=True, check=False, timeout=30
        )
    except OSError, subprocess.TimeoutExpired:
        return "unknown"
    if probe.returncode != 0 or not probe.stdout.strip():
        return "unknown"
    return probe.stdout.strip().splitlines()[0]


#: How long (seconds) a restart waits for dev-org's own engine sessions to
#: drain before it brings the services back up — the bounded stop the manual
#: procedure never had. A delivery that has not finished in this window makes
#: the restart give up and touch nothing (CLI-R47's "once no attempt runs").
#: ``restart --timeout`` overrides it.
_RESTART_DRAIN_SECONDS_DEFAULT = 2 * 3600
#: Seconds between one drain check and the next, while a restart waits.
_RESTART_DRAIN_POLL = 5


def _drain_until_clean(
    *,
    bound: int,
    live_detail: Callable[[], str],
    poll: int = _RESTART_DRAIN_POLL,
    now: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[bool, str]:
    """Wait the bounded window for a clean drain; ``(drained, last detail)``.

    Polls the safe-moment check (no live engine session, no live delivery) and
    reports ``not yet — <detail>`` on each still-live check, journaling the
    wait reason, so a restart that has to wait is inspectable. Returns True the
    moment the drain is clean, or False once ``bound`` seconds have passed
    without one — a delivery that will not finish in the window. ``now`` and
    ``sleep`` are injectable so a test can drive the wait without delaying.
    """
    deadline = now() + bound
    while True:
        detail = live_detail()
        if not detail:
            return True, ""
        print(f"dev-org restart: not yet — {detail}")  # noqa: T201
        _journal_restart_step("drain", f"waiting: {detail}")
        remaining = deadline - now()
        if remaining <= 0:
            return False, detail
        sleep(min(poll, remaining))
        if now() >= deadline:
            return False, detail


def restart(
    args: argparse.Namespace, *, live_sessions: Callable[[], int], live_detail: Callable[[], str]
) -> int:
    """``dev-org restart``: stop, drain, then start (``--update`` between).

    The convenience alias of the three-phase restart the dangerous procedure
    made manual: ``stop`` (take the loop to stopped without ever cutting a
    delivery), then — once every live delivery has drained, waited for with a
    bounded ``not yet`` report — ``start`` (bring the OpenCode services up in
    the now-safe window), and with ``--update`` an ``update`` in the stopped
    window between drain and start. Each phase and each wait reason is printed
    and journaled, so a restart is inspectable. A restart that waits out its
    bound (default 2 h, ``--timeout`` to change it) exits non-zero and touches
    nothing: it has already drained nothing further and starts nothing.
    """
    steps: list[tuple[str, Callable[[], int]]] = [("stop", lambda: stop_loop(args))]
    if getattr(args, "update", False):
        # ``restart --update`` means a real upgrade in the stopped window, so
        # the update phase carries ``--apply`` (plain ``dev-org update`` only
        # reports, to keep a careless call from upgrading the live engine).
        apply_args = _copy_namespace(args, apply=True)
        steps.append(("update", lambda: update_engine(apply_args, live_sessions=live_sessions)))
    steps.append(("start", lambda: start_loop(args)))
    for name, phase in steps:
        print(f"dev-org restart: {name} ...")  # noqa: T201
        code = phase()
        _journal_restart_step(name, "restart phase ran")
        if code != 0:
            return code
        # The drain is the safety of the whole procedure: it separates the
        # stopped window (where an upgrade or a start may land) from any
        # delivery still running, so an upgrade never lands under a live
        # engine and a start never begins one. It runs after ``stop`` (which
        # never cuts a delivery) and before the next phase, whatever it is.
        if name == "stop":
            drained, detail = _drain_until_clean(
                bound=int(float(getattr(args, "timeout", None) or _RESTART_DRAIN_SECONDS_DEFAULT)),
                live_detail=live_detail,
            )
            if not drained:
                print(f"dev-org restart: giving up — not clean after the bound ({detail})")  # noqa: T201
                _journal_restart_step("drain", f"timeout: {detail}")
                return 1
            print("dev-org restart: drained; no delivery is live, the services may go up")  # noqa: T201
            _journal_restart_step("drain", "clean")
    print("dev-org restart: stopped, restarted, and ready.")  # noqa: T201
    return 0


def _copy_namespace(source: argparse.Namespace, **overrides: object) -> argparse.Namespace:
    """A copy of an argparse namespace with a few fields overridden.

    ``restart`` composes phases that each read the shared args; a phase that
    needs a different flag (an ``update`` that must ``--apply`` under
    ``restart --update``, where a plain ``dev-org update`` only reports) gets
    its own copy so the shared namespace is never mutated.
    """
    # argparse is a TYPE_CHECKING-only import here; a namespace copy is built
    # from its own dict so no runtime import of argparse is needed.
    return type(source)(**{**vars(source), **overrides})
