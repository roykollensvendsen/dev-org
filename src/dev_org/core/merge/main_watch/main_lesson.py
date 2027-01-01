"""Say why main turned red, once it is green again (issue #4423).

A mend makes the failing tests pass, but it never asks why they failed, so
the same kind of break comes back. Once a mend has landed and main is green,
this names the cause of each failing test in the red stretch:

- ``one-merge``: one merge in the stretch is tied to the test;
- ``merges-together``: two or more merges are tied to it, each green alone;
- ``limit-crept``: no merge touches the test's file or names it, so a
  measured limit crept past its line.

A merge is tied to a test by :func:`main_watch.points_to`. The lesson is a
ready issue that names the merges, the tests and one prevention per kind.
Filing it is the caller's job (ADR-DEV-012).
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from dev_org.core.merge.main_watch.main_watch import points_to

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.results.main_runs import MainRun, Merge

#: The title mark of a lesson issue; the red stretch's first commit follows it.
LESSON_MARK = "Why main turned red"

ONE_MERGE = "one-merge"
MERGES_TOGETHER = "merges-together"
LIMIT_CREPT = "limit-crept"

#: One prevention for each cause kind.
PREVENTION = {
    ONE_MERGE: (
        "Run the failing test in the merge's own checks, so a break of one merge is red before it lands."
    ),
    MERGES_TOGETHER: (
        "Check a pull request against the newest main before it merges, so two merges "
        "that are green alone cannot land red together."
    ),
    LIMIT_CREPT: (
        "Warn while a measured limit is within a margin of its line, so the board hears of "
        "the creep before a merge crosses it."
    ),
}


@dataclasses.dataclass(frozen=True)
class Cause:
    """Why one failing test failed: its kind and the merges tied to it."""

    test: str
    kind: str
    merges: tuple[Merge, ...]


def _kind(tied: Sequence[Merge]) -> str:
    """The cause kind from how many merges are tied to a test."""
    if not tied:
        return LIMIT_CREPT
    return ONE_MERGE if len(tied) == 1 else MERGES_TOGETHER


def failing_in(red: Sequence[MainRun]) -> list[str]:
    """Every named test that failed in the red stretch, once each, in the order first seen.

    A bare check name such as ``checks`` is no test, so it is left out.
    """
    seen: dict[str, None] = {}
    for run in red:
        seen.update(dict.fromkeys(test for test in run.failing_tests if "::" in test))
    return list(seen)


def _messages(red: Sequence[MainRun], test: str) -> list[str]:
    """The assertion lines one test left in the red stretch."""
    return [message for run in red for name, message in run.failure_messages if name == test]


def causes(red: Sequence[MainRun], merges: Sequence[Merge]) -> list[Cause]:
    """The cause of each failing test in the red stretch, given the merges in it."""
    found = []
    for test in failing_in(red):
        messages = _messages(red, test)
        tied = tuple(merge for merge in merges if points_to(merge, [test], messages))
        found.append(Cause(test, _kind(tied), tied))
    return found


def lesson_title(red: Sequence[MainRun]) -> str:
    """The lesson's title, one per red stretch: it names the stretch's first red commit."""
    return f"{LESSON_MARK} at {red[0].sha[:12]}"


def _cause_line(cause: Cause) -> str:
    """One failing test, its kind and its merges."""
    merges = ", ".join(f"PR #{merge.number} ({merge.title})" for merge in cause.merges) or "no merge"
    return f"- `{cause.test}`: `{cause.kind}`, tied to {merges}."


def lesson_body(red: Sequence[MainRun], merges: Sequence[Merge], found: Sequence[Cause]) -> str:
    """The lesson's body in the slice grammar: why, the causes, one prevention per kind."""
    kinds = list(dict.fromkeys(cause.kind for cause in found))
    names = ", ".join(f"PR #{merge.number}" for merge in merges) or "none"
    lines = [
        "## Why",
        "",
        f"Main was red from {red[0].sha[:12]} ({red[0].finished:%d.%m %H:%M} UTC) until a mend landed.",
        f"The merges in the red stretch: {names}. Kinds of cause: {', '.join(f'`{k}`' for k in kinds)}.",
        "",
        "## Failing tests and their cause",
        "",
        *[_cause_line(cause) for cause in found],
        "",
        "## Acceptance criteria",
        "",
        *[f"- [ ] {n}. `{kind}`: {PREVENTION[kind]}" for n, kind in enumerate(kinds, start=1)],
        "",
        "## Depends on",
        "",
        "- nothing",
    ]
    return "\n".join(lines)


def lesson_for(red: Sequence[MainRun], merges: Sequence[Merge]) -> tuple[str, str] | None:
    """The lesson's title and body for a mended red stretch, or None when no test was named."""
    found = causes(red, merges)
    if not red or not found:
        return None
    return lesson_title(red), lesson_body(red, merges, found)
