"""Whether an issue asks a delivery to grow an expert that is already full.

A module expert (a module's ``AGENTS.md`` under ``src/``) and a domain
expert (``experts/<domain>.md``) hold at most ``EXPERT_LIMIT`` lines
(MOD-R8, issue #1461). An issue whose criterion names an expert already at
the limit can only end in a red check, so the ready check refuses it
(issue #2525). The guard test and this gate read the same limit.

Which experts an issue names is read in :mod:`dev_org.core.expert_names`,
so this module imports nothing of dev-org and the board leans on a stable one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import collections.abc

#: The most lines an expert may hold (MOD-R8); ``tests/test_agent_files.py`` reads it too.
EXPERT_LIMIT = 60


def full_expert_reasons(expert_lines: collections.abc.Mapping[str, int]) -> list[str]:
    """One reason per named expert already at or over the limit, saying what to do instead."""
    return [
        f"{path} already holds {lines} lines (the limit is {EXPERT_LIMIT}): put the detail "
        "in the pull request or a design note, and leave at most one line in the expert pointing to it"
        for path, lines in expert_lines.items()
        if lines >= EXPERT_LIMIT
    ]
