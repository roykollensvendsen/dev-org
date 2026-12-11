"""The ``work`` command: pick the next clear issue and deliver it."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org import cli_shell, service
from dev_org.cli_shell import CliError
from dev_org.commands.merge import _merge_pass
from dev_org.core.delivery import DeliveryError

if TYPE_CHECKING:
    import argparse
    import pathlib


def work(args: argparse.Namespace) -> int:
    """Choose the next clear issue from the board and deliver it.

    By default this is the loop's selection step: read the open issues,
    pick the highest-priority eligible one (a delivery, no blockers, no
    open PR, no human decision needed), and run one delivery on it. A
    guard limits it to one delivery per run, and it refuses when no issue
    is clear. This runs one pass of the BoardLoop service (issue #104),
    so the same choice-and-deliver logic and its audit events are shared
    with the periodic loop.

    With ``--loop`` the same BoardLoop keeps running: each cycle it re-fetches
    the board and, while a lane is free and an eligible issue's expected files
    do not overlap a delivery in flight, starts it on its own lane running
    parallel to the others (DEL-R15: at most ``--max-concurrent``, default
    two). It sleeps ``--interval`` seconds between cycles until interrupted or
    ``--max-cycles`` is reached (issue #212). The loop's events land on the
    same follow trace, so a continuously running dev-org is as observable as
    a one-pass run. ``--interval 0`` is allowed for tests and scheduled runs.
    """
    if args.dry_run:
        return service._work_dry_run(args.repo)
    # The loop knows exactly the labels of BOARD-R9 and creates a missing one
    # with its description before the first look (never an area: label).
    service._ensure_loop_labels(args.repo)

    def fetch() -> list[service.BoardIssue]:
        # BOARD-R39 / AC3: a command that needs the board exits 3 when GitHub
        # cannot be read, and never picks from a copy it remembers.
        try:
            return service._fetch_open_issues(args.repo)
        except DeliveryError as error:
            raise cli_shell.unreachable(
                "the board cannot be read", why=str(error), next_step="dev-org status"
            ) from error

    def deliver(issue: service.BoardIssue) -> object:
        return service._run_delivery(args, external_id=f"GH-{issue.external_id}")

    loop = service.BoardLoop(
        fetch=fetch,
        deliver=deliver,
        on_event=service._loop_event_sink(),
        stop_requested=service._loop_stop_marker(),
        reconcile=service._reconcile_hook(args.repo),
        check_checkout=service.checkout_staleness,
        max_concurrent=int(getattr(args, "max_concurrent", 2)),
        measure_delivery=service._delivery_work_measure(args.repo),
        merge_pass=lambda: _loop_merge_pass(args),
        check_blocked=_loop_check_blocked,
    )
    if getattr(args, "loop", False):
        return _run_loop(args, loop)
    chosen = loop.run_once()
    if chosen is None:
        issues = fetch()
        reasons = [f"#{i.external_id}: {service.eligible(i)}" for i in issues]
        print("dev-org work: no clear eligible issue to deliver right now.")  # noqa: T201
        for reason in reasons:
            print(f"  {reason}")  # noqa: T201
        return 1
    return 0


def _loop_merge_pass(args: argparse.Namespace) -> None:
    """One merge pass each round: rebase, wait for green, merge one PR.

    The loop is the operator step by itself (t-GH-462): the same gate
    machinery as ``dev-org merge`` runs each round. A missing merge identity
    or an unreadable board must never stop a delivery, so the pass runs
    quietly and a refusal is logged, not fatal.
    """
    try:
        _merge_pass(args, quiet=True)
    except CliError as error:
        print(f"dev-org work: merge skipped: {error}")  # noqa: T201


def _loop_check_blocked() -> None:
    """Run the blockage check so the BLOCKED notice stays written.

    The loop inherits the night watch's blockage step (t-GH-462): the same
    ``night-blockage.sh`` the health cron and morning report use, so
    grinding, a full disk, or an aborted branch still page the operator even
    with no watch process running.
    """
    root = service._checkout_root()
    if root is None:
        return
    _run_blockage_script(root / "scripts" / "night-blockage.sh")


def _run_blockage_script(script: pathlib.Path) -> None:
    """Run one blockage-check script; a missing or failing script is ignored.

    The path is a fixed repository-relative resource the loop's own checkout
    provides, never caller input (S603/S607).
    """
    subprocess.run(["/bin/bash", str(script)], check=False)  # noqa: S603 - a fixed checkout script


def _run_loop(args: argparse.Namespace, loop: service.BoardLoop) -> int:
    """Run the periodic loop to its stop or its budget, and report the end.

    A periodic run: the BoardLoop itself paces the re-fetch, so dev-org runs
    continuously instead of one pass per process invocation. A graceful stop
    is the loop's boundary-stop (issue #225): SIGINT and the loop-wide
    ``dev-org interrupt`` ask it to stop between cycles, letting an active
    delivery finish instead of cutting it mid-run. The refuse-at-start guard
    (t-GH-441) turns a checkout behind ``origin/main`` into one clear line
    and a non-zero exit, so a stale checkout never starts a session.
    """
    service._install_loop_stop_signals(loop)
    try:
        delivered = loop.run(max_cycles=args.max_cycles, interval_s=args.interval)
    except service.CheckoutStaleError as error:
        # A checkout behind origin/main never starts a session (t-GH-441).
        service._consume_stop_marker()
        print(f"dev-org work: {error}")  # noqa: T201
        return 1
    # Read the request before consuming it: the marker half of
    # ``requested_stop`` is the file itself, so reading after the consume
    # always saw no request and a marker stop ended the loop without a word.
    requested_stop = loop.requested_stop
    # A graceful stop request is one-shot: consume it so a later, intentional
    # start (a new version taking over) is not stopped by a stale request.
    service._consume_stop_marker()
    if requested_stop:
        print(  # noqa: T201
            "dev-org work: graceful stop requested; the active delivery finished "
            "and the loop stopped at the next boundary."
        )
    if delivered == 0:
        print("dev-org work: no clear eligible issue delivered in this loop run.")  # noqa: T201
        return 1
    return 0
