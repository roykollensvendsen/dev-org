"""What the next attempt is told about the one before (DEL-R37, DEL-R40).

Uncommitted work is never erased and never blocks its issue: the next
attempt continues in the same working copy. Its brief gets one section
naming what the attempt before left: the kept work, at most three failing
tests, the conflicting files and the operator's answer.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The most failing tests the brief names.
MAX_FAILING_TESTS = 3


@dataclass(frozen=True)
class LeftBehind:
    """What one attempt left for the next."""

    kept_files: tuple[str, ...] = ()
    failing_tests: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    answer: str | None = None


def brief_section(left: LeftBehind) -> str:
    """The brief's section on the attempt before; empty when it left nothing."""
    lines: list[str] = []
    if left.kept_files:
        lines.append("Kept work in this working copy (continue it, do not start over):")
        lines.extend(f"- {name}" for name in left.kept_files)
    if left.failing_tests:
        lines.append("Failing tests:")
        lines.extend(f"- {name}" for name in left.failing_tests[:MAX_FAILING_TESTS])
    if left.conflicts:
        lines.append("Files that conflicted with main:")
        lines.extend(f"- {name}" for name in left.conflicts)
    if left.answer:
        lines.append(f"The operator answered: {left.answer}")
    if not lines:
        return ""
    return "\n".join(["## The attempt before", *lines])


__all__ = ["MAX_FAILING_TESTS", "LeftBehind", "brief_section"]
