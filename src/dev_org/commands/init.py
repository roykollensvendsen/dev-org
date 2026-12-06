"""The ``init`` command: establish the project startup contract."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.cli_shell import not_built

if TYPE_CHECKING:
    import argparse


def init(args: argparse.Namespace) -> int:
    """Map the repo, CI, board, and resources; establish project links."""
    del args  # the startup contract is issue #4; arguments will be added with it
    raise not_built("init")
