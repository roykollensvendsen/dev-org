"""The hint ``status`` prints when the loop has refused every pick (CLI-R46).

The core decides whether that is so (:mod:`dev_org.core.board.loop.refused_picks`); this
module only puts the refusal it found into the hint's words.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell

if TYPE_CHECKING:
    from dev_org.core.board.loop.refused_picks import Refusal


def show(refusal: Refusal) -> None:
    """Print the hint and its ``next:`` line, on stderr like every hint (CLI-R5)."""
    cli_shell.hint(f"the loop has refused every pick since it started: {refusal.reason}")
    cli_shell.progress(f"  next: {refusal.fix}")


__all__ = ["show"]
