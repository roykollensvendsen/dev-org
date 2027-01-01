"""The ``deliver`` command: run one live delivery to a PR."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import dry_run
from dev_org.entries.cli.cli_shell import CliError, issue_arg, result
from dev_org.entries.commands import wiring
from dev_org.entries.commands.deliver import deliver_guard
from dev_org.entries.commands.stop import stop_issue
from dev_org.service.delivery import delivery_wiring
from dev_org.service.journal.sinks.engine_refusal import journal_deliver_refusal
from dev_org.service.loop import service

if TYPE_CHECKING:
    import argparse


def deliver(args: argparse.Namespace) -> int:
    """Run one live delivery: a real issue to a real PR.

    Needs the GitHub App id (``GITHUB_APP_ID`` in
    ``~/.config/dev-org/keys.env``) and the app's private key
    (``~/.config/dev-org/dev-org-app.pem``). The engine is OpenCode over
    ACP, run in a fresh working copy of this repository, unless ``--engine
    claude-code`` names the Claude Code adapter (t-GH-284), which works
    unattended with the operator's own login and stops at the settings'
    five-hour window budget. Its session authenticates with the settings'
    engine platform key in the same
    ``keys.env`` (a line such as ``ENGY_API_KEY=<sk-engy-...>``), never an
    ambient credential (ADR-DEV-039, t-GH-436). ``dev-org deliver
    <issue>`` answers within five seconds because the checks of DEL-R33 come
    first (CLI-R27): an issue that is not clear to deliver is refused with
    exit code 1, ``code`` ``wrong_state`` and its reason, and a stopped
    attempt's hold is released so the loop may pick the issue again
    (CLI-R37). With ``--wait`` it then prints what ``dev-org log <issue>
    --follow`` prints until the attempt ends. A command that is allowed but
    not possible in the present state changes nothing and exits 1, naming
    the state and a ``next:`` command (CLI-R28).
    """
    issue = issue_arg(getattr(args, "issue", "") or None, command="deliver")
    if args.dry_run:
        # DEL-R34: the dry run makes the checks a real start makes and gives
        # its verdict, framed ``would be refused``, while writing nothing. With
        # ``--place`` it lists every check made before renting (issue #2853).
        return dry_run.deliver(
            issue,
            args,
            guard=lambda: deliver_guard.guard_deliverable(issue, repo=args.repo),
            wiring=wiring.delivery_wiring,
        )
    # CLI-R27 / DEL-R33: the board checks come before any lease, engine
    # session or writing, so a real refusal is the whole answer in a moment.
    _guard_and_log(issue, repo=args.repo)
    stop_issue.deliver_restart_stopped(issue)
    try:
        if getattr(args, "wait", False):
            return delivery_wiring._run_delivery_followed(args, external_id=f"GH-{issue}", show=result)
        return delivery_wiring._run_delivery(args, external_id=f"GH-{issue}")
    except service.DeliveryRefusedError as refusal:
        # A refused delivery carries its full diagnosis (t-GH-615): print the
        # error/why/next to the operator and journal them to the trace, so the
        # one-shot answer and the later view agree instead of the cause living
        # only on this terminal.
        return delivery_wiring.refused_exit(refusal)


def _guard_and_log(issue: int, *, repo: str) -> None:
    """Make the board checks, and log a refusal with the words ``deliver`` prints (LOG-R28).

    The refusal still reaches the operator as the command's error; the log
    keeps the same ``why:`` and ``next:`` lines, so a later reader of
    ``dev-org log`` learns the cause without running the command again.
    """
    try:
        deliver_guard.guard_deliverable(issue, repo=repo)
    except CliError as error:
        reason = deliver_guard.refusal_code(error.message)
        journal_deliver_refusal(
            issue, error=error.message, why=error.why or "", next_step=error.next, reason=reason
        )
        raise
