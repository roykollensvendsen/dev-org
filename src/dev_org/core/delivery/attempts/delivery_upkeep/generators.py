"""The list of scripts that print a generated block into a page (issue #2164).

Some pages carry a block printed by a script. A block a delivery must keep
current is listed in ``GENERATORS``: ``dev-org check`` runs each one's check,
and a delivery runs each one's rewrite before its local checks.

The module list and the layer diagram are no longer among them (issue #4315).
Every delivery that redrew them shared a file with every other, so they are
listed in ``DRAWN_ON_MAIN`` instead: the loop's upkeep redraws them from main
in one pull request, and a delivery never touches them. The copies of
commands' ``--help`` output joined them for the same reason (issue #4424).

The list lives outside the delivery package (issue #5306), so ``dev-org
check`` reads it without reaching the runner; the rewrite itself stays in
:mod:`dev_org.core.delivery.steps.delivery.generators`.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Generator:
    """One script that writes a generated block, with its check and rewrite lines."""

    script: str

    @property
    def rewrite(self) -> str:
        """The command line that rewrites the block in place."""
        return f"uv run python {self.script}"

    @property
    def check(self) -> str:
        """The command line that only says whether the block is out of date."""
        return f"{self.rewrite} --check"


#: The generators a delivery runs, and whose check ``dev-org check`` runs. A
#: page printed from the code goes in ``DRAWN_ON_MAIN`` instead (issue #4315).
GENERATORS: tuple[Generator, ...] = ()

#: The pages printed from the code that only main's upkeep redraws
#: (``scripts/layer_diagram.py --upkeep``), never a delivery (issue #4315).
DRAWN_ON_MAIN: tuple[Generator, ...] = (
    Generator("scripts/sync_documented_output.py"),
    Generator("scripts/layer_diagram.py"),
    Generator("scripts/sync_help_copies.py"),
)
