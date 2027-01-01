"""Which expert files an issue's acceptance criteria name.

A module expert is a module's ``AGENTS.md`` under ``src/``, and a domain
expert is ``experts/<domain>.md``. The gateway reads the line count of each
expert an issue names (issue #2525); the limit those counts are held to
stays with the board's file rules in :mod:`dev_org.model.board.board_files`.
"""

from __future__ import annotations

import re

from dev_org.model.slices.slice_parser import parse_issue

_EXPERT_PATH = re.compile(r"\b(src/[\w./-]*AGENTS\.md|experts/[\w-]+\.md)")


def named_experts(body: str) -> tuple[str, ...]:
    """The expert files the issue's acceptance criteria name, in order, once each."""
    found: dict[str, None] = {}
    for criterion in parse_issue(body).criteria:
        found.update(dict.fromkeys(_EXPERT_PATH.findall(criterion.text)))
    return tuple(found)
