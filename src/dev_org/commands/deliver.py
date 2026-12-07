"""The ``deliver`` command: run one live delivery to a PR."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import service
from dev_org.cli_shell import Exit, resolve_issue, result

if TYPE_CHECKING:
    import argparse


def deliver(args: argparse.Namespace) -> int:
    """Run one live delivery: a real issue to a real PR.

    Needs the GitHub App id (``GITHUB_APP_ID`` in
    ``~/.config/dev-org/keys.env``) and the app's private key
    (``~/.config/dev-org/dev-org-app.pem``). The engine is OpenCode over
    ACP, run in a fresh working copy of this repository.
    """
    issue = resolve_issue(
        getattr(args, "issue_positional", None), getattr(args, "issue", None), command="deliver"
    )
    if args.dry_run:
        result(f"dev-org deliver: would deliver GH-{issue} on {args.repo} (dry run, no PR)")
        return Exit.OK
    return service._run_delivery(args, external_id=f"GH-{issue}")
