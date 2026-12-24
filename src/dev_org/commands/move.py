"""``dev-org move SOURCE NAME TARGET``: move one symbol and rewrite its imports (issue #3718).

The command knows only the move contract (ADR-DEV-012): ``quality_reading.mover_for``
picks the mover of the checkout's language. It prints each file the mover
changed; when NAME is missing or the language has no mover, nothing changes and
the command says which, with exit code 1.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_errors, cli_shell, quality_reading
from dev_org.core.adapter_contracts.move import MOVED

if TYPE_CHECKING:
    import argparse


def move(args: argparse.Namespace) -> int:
    """Run the checkout's mover and print the files it changed."""
    if None in (args.source, args.name, args.target):
        raise cli_errors.usage(
            "dev-org move needs SOURCE NAME TARGET",
            next_step="dev-org move src/pkg/a.py helper src/pkg/b.py",
        )
    root = Path.cwd()
    result = quality_reading.mover_for(root).move(root, args.source, args.name, args.target)
    if result.status != MOVED:
        cli_shell.result(f"moved nothing ({result.status}): {result.reason}")
        return 1
    cli_shell.result(f"moved {args.name} from {args.source} to {args.target}; changed:")
    for path in result.changed:
        cli_shell.result(f"  {path}")
    return 0
