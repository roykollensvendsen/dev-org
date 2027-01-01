"""A pure move proves itself with unchanged passing tests (t-GH-1086).

dev-org counts a named test as a criterion's evidence only when the branch
changed a line inside it: a test that merely stands unchanged proves nothing
new. A move that must change no behaviour is the exception. Its evidence is
the old tests passing as they were. On 16 December three module slices passed
every check and still became drafts for this reason.
"""

from __future__ import annotations

#: The commit types that change no behaviour: code moved, or tests re-pointed.
MOVE_TYPES = ("refactor:", "refactor(", "test:", "test(")


def only_moves(subjects: str) -> bool:
    """Whether every commit subject (one per line) is a refactor or a test change."""
    lines = [line.strip() for line in subjects.splitlines() if line.strip()]
    return bool(lines) and all(line.startswith(MOVE_TYPES) for line in lines)
