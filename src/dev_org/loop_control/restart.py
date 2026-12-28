"""The loop's drain, restart and engine update (issue #1040, slice S3).

``dev-org restart`` is stop, a bounded drain, and start, with ``dev-org
update`` in the stopped window between when asked. What counts as live comes
from the caller: the service owns the process table and the attempts folder,
so it hands its own two checks in, and this module never imports it.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org import checkout_staleness, cli_errors, settings
from dev_org.loop_control import start_loop, stop_loop
from dev_org.loop_control.restart_need import RESTART, RestartNeed, restart_need

if TYPE_CHECKING:
    import argparse
    import pathlib
    from collections.abc import Callable


def restart_need_between(root: pathlib.Path, old: str, new: str) -> RestartNeed:
    """Whether the commits from ``old`` to ``new`` in ``root`` need the loop restarted (DEL-R58).

    A range git cannot read restarts the loop, as a path the decision cannot
    place does: a missed restart runs old code.
    """
    merged = checkout_staleness.merged_since(root, old, new)
    if merged is None:
        return RestartNeed(RESTART, f"git cannot read the commits {old[:12]}..{new[:12]}")
    paths, bodies = merged
    return restart_need(paths, bodies)


#: The default OpenCode version ``dev-org update`` upgrades to, and the
#: ``--version`` that pins or rolls back to a named version. The engine is
#: upgraded only while dev-org is stopped, so an upgrade never lands under a
#: running delivery (CLI-R47).
_UPDATE_DEFAULT_TARGET = "latest"


def journal_restart_step(step: str, detail: str) -> None:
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


def update_engine(args: argparse.Namespace, *, live_count: Callable[[], int]) -> int:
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
    live = live_count()
    if live > 0:
        message = f"stop first: {live} session(s) running"
        raise cli_errors.wrong_state(
            message,
            why="an upgrade cannot land under a live delivery engine",
            next_step="dev-org stop && dev-org update",
        )
    engine = shutil.which("opencode")
    if engine is None:
        message = "opencode is not installed (nothing to upgrade)"
        raise cli_errors.failed(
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
        raise cli_errors.failed(message) from None
    except subprocess.TimeoutExpired as error:
        message = f"opencode upgrade ran past its bound: {error}"
        raise cli_errors.failed(message) from None
    journal_restart_step("update", f"upgraded opencode to {target}")
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip().splitlines()
        message = f"opencode upgrade failed (exit {done.returncode})"
        raise cli_errors.failed(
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


def age_s(value: object) -> str:
    """A ``started_epoch`` as a human age, e.g. ``1m 24s``, or ``unknown``."""
    if not isinstance(value, (int, float)):
        return "unknown"
    second = 1
    minute = 60 * second
    hour = 60 * minute
    seconds = max(0, int(time.time() - float(value)))
    if seconds < minute:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, minute)
    if minutes < hour:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, hour)
    return f"{hours}h {minutes}m"


def drain_until_clean(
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
    ``sleep`` are injectable so a test can drive the wait without delaying;
    ``live_detail`` is the caller's check of what still runs.
    """
    deadline = now() + bound
    while True:
        detail = live_detail()
        if not detail:
            return True, ""
        print(f"dev-org restart: not yet — {detail}")  # noqa: T201
        journal_restart_step("drain", f"waiting: {detail}")
        remaining = deadline - now()
        if remaining <= 0:
            return False, detail
        sleep(min(poll, remaining))
        if now() >= deadline:
            return False, detail


def restart(
    args: argparse.Namespace, *, live_count: Callable[[], int], live_detail: Callable[[], str]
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
        steps.append(("update", lambda: update_engine(apply_args, live_count=live_count)))
    steps.append(("start", lambda: start_loop(args)))
    for name, phase in steps:
        print(f"dev-org restart: {name} ...")  # noqa: T201
        code = phase()
        journal_restart_step(name, "restart phase ran")
        if code != 0:
            return code
        # The drain is the safety of the whole procedure: it separates the
        # stopped window (where an upgrade or a start may land) from any
        # delivery still running, so an upgrade never lands under a live
        # engine and a start never begins one. It runs after ``stop`` (which
        # never cuts a delivery) and before the next phase, whatever it is.
        if name == "stop":
            drained, detail = drain_until_clean(
                live_detail=live_detail,
                bound=int(float(getattr(args, "timeout", None) or _RESTART_DRAIN_SECONDS_DEFAULT)),
            )
            if not drained:
                print(f"dev-org restart: giving up — not clean after the bound ({detail})")  # noqa: T201
                journal_restart_step("drain", f"timeout: {detail}")
                return 1
            print("dev-org restart: drained; no delivery is live, the services may go up")  # noqa: T201
            journal_restart_step("drain", "clean")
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
