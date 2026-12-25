"""The generated blocks a delivery rewrites before its checks (issue #2164).

Some pages carry a block printed by a script, and a check refuses the page
when the block is out of date. Each such script has a rewrite mode. This
file names them once: ``dev-org check`` runs each one's check, and a
delivery runs each one's rewrite before its local checks and commits what
changed as a commit of its own, so a moved module never fails on a stale
print (issue #2129).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks import run_check

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

#: How long one rewrite may run; it prints a list, so a few minutes is ample.
_REWRITE_TIMEOUT_S = 5 * 60

#: The subject of the commit that carries the rewritten blocks.
GENERATED_SUBJECT = "docs: Rewrite the generated blocks the checks compare"

_GENERATED_BODY = (
    "Some pages print the output of a command, and a check refuses a stale print.\n"
    "The delivery ran each generator before its checks; this commit holds what they rewrote."
)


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


#: Every generator whose check has a rewrite mode. A new generated block is
#: added here only; ``dev-org check`` and the delivery both read this list.
#: The layer diagram stays after the module list, which is the first gate, so
#: an ordering expectation in the documented-commands test keeps its place.
GENERATORS: tuple[Generator, ...] = (
    Generator("scripts/sync_documented_output.py"),
    Generator("scripts/layer_diagram.py"),
)


def _changed(git: Callable[..., str]) -> set[str]:
    """The paths ``git status`` names as changed or new in the working tree."""
    return {line[3:].strip() for line in git("status", "--porcelain").splitlines() if line.strip()}


def rewrite_generated(
    workdir: pathlib.Path,
    git: Callable[..., str],
    generators: tuple[Generator, ...] = GENERATORS,
) -> list[str]:
    """Run each generator present in ``workdir`` and commit what it changed.

    A generator whose script the project lacks is skipped, so a project
    without it is untouched. Only the paths the generators changed are
    staged; returns them, sorted, and an empty list when nothing changed.
    """
    before = _changed(git)
    for generator in generators:
        if not (workdir / generator.script).is_file():
            continue
        run_check(generator.rewrite, cwd=workdir, env=os.environ, timeout=_REWRITE_TIMEOUT_S)
    written = sorted(_changed(git) - before)
    if written:
        git("add", "--", *written)
        git("commit", "-m", GENERATED_SUBJECT, "-m", _GENERATED_BODY)
    return written
