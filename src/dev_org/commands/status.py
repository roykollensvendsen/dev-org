"""The ``status`` command: what runs, what is next, what needs you.

The overview itself is built by its own slice (CLI-R9-CLI-R12); until it is,
the command is named by the specification and honestly reports that this
generation does not have it yet (CLI-R32). ``dev-org`` with no command runs
exactly this command (CLI-R2).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.cli_shell import not_built

if TYPE_CHECKING:
    import argparse


def status(args: argparse.Namespace) -> int:
    """Show what runs, what is next, and what needs the operator."""
    del args
    raise not_built("status")
