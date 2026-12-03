"""The ``init`` command: establish the project startup contract."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse


def init(args: argparse.Namespace) -> int:
    """Map the repo, CI, board, and resources; establish project links."""
    del args  # the startup contract is issue #4; arguments will be added with it
    print("dev-org init: not implemented yet; issue #4 defines the startup contract")  # noqa: T201
    return 0
