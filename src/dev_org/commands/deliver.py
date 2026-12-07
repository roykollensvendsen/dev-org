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
    ACP, run in a fresh working copy of this repository.
    """
    issue = issue_arg(getattr(args, "issue", "") or None, command="deliver")
    # The operator asked for this issue by name: take back a stop of it, so
    # the attempt goes on from the kept work (CLI-R37, DEL-R45).
    service._clear_issue_stop(issue)
    if args.dry_run:
        result(f"dev-org deliver: would deliver GH-{issue} on {args.repo} (dry run, no PR)")
        return Exit.OK
    return service._run_delivery(args, external_id=f"GH-{issue}")
