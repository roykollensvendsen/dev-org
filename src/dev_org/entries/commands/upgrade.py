"""The ``upgrade`` command: bring the hub's own dev-org code up to date (issue #1432).

``dev-org upgrade`` moves the checkout dev-org runs from to the newest
``main`` of its repository, syncs its environment, and prints the old and new
commit. The same step runs on its own from ``dev-org work --loop
--upgrade-every 1h``; the policy of when lives in :mod:`dev_org.core.run.machines.hub_upgrade`.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from dev_org.core.run.machines.hub_upgrade import (
    RESTART_OWNER_ENV,
    CodeWatch,
    IdleUpgrade,
    Upgraded,
    UpgradeError,
    loop_owns_restarts,
    parse_period,
    stop_for_upgrade,
)
from dev_org.service.loop import checkout_staleness
from dev_org.service.loop.loop_control.restart_need import RESTART, RestartNeed, restart_need

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

#: The command that syncs the checkout's environment after it moved.
SYNC_COMMAND: tuple[str, ...] = ("uv", "sync")
_GIT_TIMEOUT_S = 120.0


def _git(root: pathlib.Path, *words: str) -> str:
    git = shutil.which("git")
    if git is None:
        msg = "git is not installed"
        raise UpgradeError(msg)
    done = subprocess.run(  # noqa: S603 - git with our own arguments
        [git, "-C", str(root), *words],
        capture_output=True,
        text=True,
        check=False,
        timeout=_GIT_TIMEOUT_S,
    )
    if done.returncode != 0:
        why = (done.stderr or done.stdout).strip().splitlines()
        msg = f"git {words[0]} failed: {why[-1] if why else 'no reason given'}; the checkout stays as it was"
        raise UpgradeError(msg)
    return done.stdout.strip()


def head(root: pathlib.Path) -> str | None:
    """The commit the checkout at ``root`` is on, or None when it cannot be read."""
    try:
        return _git(root, "rev-parse", "HEAD")
    except UpgradeError, subprocess.TimeoutExpired:
        return None


def restart_need_between(root: pathlib.Path, old: str, new: str) -> RestartNeed:
    """Whether the commits from ``old`` to ``new`` in ``root`` need the loop restarted (DEL-R58).

    A range git cannot read restarts the loop, as a path the decision cannot
    place does: a missed restart runs old code.
    """
    try:
        paths = _git(root, "diff", "--name-only", old, new)
        bodies = _git(root, "log", "--format=%B%x00", f"{old}..{new}")
    except UpgradeError, subprocess.TimeoutExpired:
        return RestartNeed(RESTART, f"git cannot read the commits {old[:12]}..{new[:12]}")
    changed = [line.strip() for line in paths.splitlines() if line.strip()]
    return restart_need(changed, [body.strip() for body in bodies.split("\0") if body.strip()])


def _judge_for(root: pathlib.Path) -> Callable[[str, str], tuple[bool, str]]:
    """The code watch's restart decision over the checkout at ``root`` (DEL-R58)."""

    def judge(old: str, new: str) -> tuple[bool, str]:
        need = restart_need_between(root, old, new)
        return need.restart, need.reason

    return judge


def _log_line(line: str) -> None:
    """Write one line to the loop's log, which is its standard output."""
    sys.stdout.write(f"dev-org work: {line}\n")
    sys.stdout.flush()


def upgrade_checkout(root: pathlib.Path, *, sync: tuple[str, ...] | None = None) -> Upgraded:
    """Move ``root`` to the newest ``main`` of its ``origin``, then sync it.

    The move is fast-forward only: a checkout with its own commits or edits
    is refused with the reason, and nothing changes. The environment is
    synced only when the commit changed.
    """
    if not (root / ".git").exists():
        msg = f"{root} is not a git checkout; nothing changed"
        raise UpgradeError(msg)
    old = _git(root, "rev-parse", "HEAD")
    _git(root, "fetch", "--quiet", "origin", "main")
    _git(root, "merge", "--ff-only", "--quiet", "FETCH_HEAD")
    new = _git(root, "rev-parse", "HEAD")
    if new != old:
        command = SYNC_COMMAND if sync is None else sync
        done = subprocess.run(  # noqa: S603 - the sync command is our own
            list(command), cwd=root, capture_output=True, text=True, check=False
        )
        if done.returncode != 0:
            msg = f"moved to {new[:12]}, but `{' '.join(command)}` failed: {done.stderr.strip()}"
            raise UpgradeError(msg)
    return Upgraded(old=old, new=new)


def hub_checkout(args: argparse.Namespace) -> pathlib.Path | None:
    """The checkout to upgrade: ``--checkout``, or the one dev-org runs from."""
    chosen = getattr(args, "checkout", None)
    if chosen:
        return pathlib.Path(chosen)
    return checkout_staleness._checkout_root()


def upgrade(args: argparse.Namespace) -> int:
    """Bring the hub's own dev-org checkout up to the newest main.

    ``dev-org upgrade`` fetches ``main`` from the checkout's ``origin``, moves
    the checkout to it (fast-forward only), runs ``uv sync`` when the commit
    changed, and prints the old and new commit. A running ``dev-org work
    --loop`` sees the new commit and starts again on it at its next cycle
    boundary, after any delivery in flight has finished. ``--checkout``
    names another checkout. Exits 1 and changes nothing more when a step fails.
    """
    root = hub_checkout(args)
    if root is None:
        sys.stdout.write("dev-org upgrade: dev-org does not run from a git checkout; nothing changed\n")
        return 1
    try:
        result = upgrade_checkout(root)
    except UpgradeError as error:
        sys.stdout.write(f"dev-org upgrade: {error}\n")
        return 1
    if result.changed:
        sys.stdout.write(f"dev-org upgrade: {result.old[:12]} -> {result.new[:12]}\n")
    else:
        sys.stdout.write(f"dev-org upgrade: already on the newest main, {result.old[:12]}\n")
    return 0


class HubWatch:
    """The loop's side of a hub upgrade: watch the code, upgrade on schedule, start again.

    Built only for ``dev-org work --loop`` running from a git checkout; any
    other run gets an empty watch that changes nothing.
    """

    def __init__(
        self,
        watch: CodeWatch | None = None,
        scheduled: IdleUpgrade | None = None,
        *,
        execv: Callable[[str, list[str]], object] = os.execv,
    ) -> None:
        """Hold the code watch, the scheduled upgrade, and how to start again."""
        self.watch = watch
        self.scheduled = scheduled
        self._execv = execv

    @classmethod
    def for_loop(
        cls,
        args: argparse.Namespace,
        busy: Callable[[], int],
        on_event: Callable[[str, dict[str, object]], None],
        root: pathlib.Path | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> HubWatch:
        """The watch for this run; ``--upgrade-every`` adds the scheduled upgrade."""
        if not getattr(args, "loop", False) or not loop_owns_restarts(os.environ.get(RESTART_OWNER_ENV)):
            return cls()
        every = getattr(args, "upgrade_every", None)
        every_s = parse_period(str(every)) if every else None
        checkout = root if root is not None else checkout_staleness._checkout_root()
        if checkout is None:
            return cls()
        scheduled = None
        if every_s is not None:
            scheduled = IdleUpgrade(
                lambda: upgrade_checkout(checkout), busy=busy, every_s=every_s, on_event=on_event, clock=clock
            )
        return cls(CodeWatch(lambda: head(checkout), _judge_for(checkout), _log_line), scheduled)

    def wrap(self, stop: Callable[[], str | None]) -> Callable[[], str | None]:
        """The loop's stop question, stopping too once the hub's code moved."""
        if self.watch is None:
            return stop
        return stop_for_upgrade(stop, self.watch, self.scheduled)

    def restart_on_new_code(self) -> None:
        """Start this same command again when the loop stopped for new code."""
        if self.watch is None or self.watch.moved_to is None:
            return
        sys.stdout.write(
            f"dev-org work: the hub now runs {self.watch.moved_to[:12]}; the loop starts again on it\n"
        )
        sys.stdout.flush()
        self._execv(sys.executable, [sys.executable, *sys.argv])
