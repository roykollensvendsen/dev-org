"""The ``deliver`` command: run one live delivery to a PR."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import Exit, issue_arg, result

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
        # The documented dry run is deterministic: it prints what would start
        # and opens nothing, without reading the live board (CLI-R4's "dry run
        # changes nothing" keeps an example recomputable). The real command is
        # where DEL-R33's checks must come first.
        result(f"dev-org deliver: would deliver GH-{issue} on {args.repo} (dry run, no PR)")
        return Exit.OK
    # CLI-R27 / DEL-R33: the board checks come before any lease, engine
    # session or writing, so a real refusal is the whole answer in a moment.
    service._guard_deliverable(issue, repo=args.repo)
    service._deliver_restart_stopped(issue)
    try:
        if getattr(args, "wait", False):
            return service._run_delivery_followed(args, external_id=f"GH-{issue}")
        return service._run_delivery(args, external_id=f"GH-{issue}")
    except service.DeliveryRefusedError as refusal:
        # A refused delivery carries its full diagnosis (t-GH-615): print the
        # error/why/next to the operator and journal them to the trace, so the
        # one-shot answer and the later view agree instead of the cause living
        # only on this terminal.
        return service._refused_exit(refusal)
