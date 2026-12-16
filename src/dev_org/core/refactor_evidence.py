"""When a passing test counts as evidence without the branch changing it (issue #1086).

A named test is evidence for a criterion only when the branch changed a
line inside it (GIT-R27): a test that merely stands unchanged proves
nothing new about behaviour the delivery added. A pure move is the
opposite case. A branch whose commits only restructure code (``refactor:``)
or only touch tests (``test:``) promises to change no behaviour, and the
proof of that promise is the existing tests passing unchanged. For such a
branch a named test that passed counts even when the branch left it as it
was. One ``feat:`` or ``fix:`` commit, or any other type, keeps the old
rule.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The commit types that promise no change in behaviour.
BEHAVIOUR_KEEPING_TYPES = frozenset({"refactor", "test"})

_TYPE_RE = re.compile(r"^([a-z]+)(?:\([^)]*\))?(!)?:")


def commit_type(subject: str) -> str | None:
    """The conventional type a commit subject opens with, or None.

    A breaking-change mark (``refactor!:``) is no pure move, so it reads
    as no type the rule accepts.
    """
    match = _TYPE_RE.match(subject.strip())
    if match is None or match.group(2):
        return None
    return match.group(1)


def is_pure_move(subjects: Iterable[str]) -> bool:
    """Whether every commit on the branch is ``refactor:`` or ``test:``.

    A branch with no commits is not a move at all, so it is False.
    """
    types = [commit_type(subject) for subject in subjects if subject.strip()]
    return bool(types) and all(kind in BEHAVIOUR_KEEPING_TYPES for kind in types)
