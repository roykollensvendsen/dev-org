"""Rewriting an issue after its split: the old issue says what moved where.

A carried-out split replaces the old issue's criteria with the ones it
keeps, adds one line per new slice naming the criteria that moved there
(BOARD-R30), and, for an umbrella that keeps no part itself, appends the
``## Split into`` list. Reading an issue body stays in
:mod:`dev_org.model.slices.slice_parser`; only the splitter writes one.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.slices.slice_parser import ACCEPTANCE_HEADING, SPLIT_INTO_HEADING

if TYPE_CHECKING:
    from dev_org.model.slices.slice_parser import Criterion


def criteria_numbers_text(numbers: tuple[int, ...]) -> str:
    """Criterion numbers as words: ``3``, ``3 and 4``, ``3, 4 and 5``."""
    parts = [str(number) for number in numbers]
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" and {parts[-1]}"


def moved_line(numbers: tuple[int, ...], new_issue: int) -> str:
    """The line that follows the kept criteria naming what moved (BOARD-R30)."""
    noun = "Criterion" if len(numbers) == 1 else "Criteria"
    return f"{noun} {criteria_numbers_text(numbers)} moved to #{new_issue}."


def rewrite_after_split(
    body: str,
    *,
    kept: tuple[Criterion, ...],
    moved: tuple[tuple[tuple[int, ...], int], ...],
    split_into: tuple[tuple[int, str], ...] | None = None,
) -> str:
    """Rewrite an issue body after its split, idempotently.

    The ``## Acceptance criteria`` section becomes the kept criteria (in
    order, ticked as they were) followed by one moved line per new slice.
    Any ``## Split into`` section an earlier partial run appended is taken
    out first, and the fresh list appended when ``split_into`` is given (an
    umbrella that no longer keeps a part itself), so running the rewrite
    twice leaves the body exactly as running it once does. Everything else
    in the body is kept byte for byte.
    """
    without_split_into = _drop_section(body, SPLIT_INTO_HEADING)
    lines = [f"- [{'x' if criterion.ticked else ' '}] {criterion.text}" for criterion in kept]
    lines.extend(moved_line(numbers, new_issue) for numbers, new_issue in moved)
    rewritten = _replace_section(without_split_into, ACCEPTANCE_HEADING, lines)
    if split_into is None:
        return rewritten
    entries = [f"- #{number} {title}".rstrip() for number, title in split_into]
    separator = "" if rewritten.endswith("\n") else "\n"
    return f"{rewritten}{separator}\n{SPLIT_INTO_HEADING}\n\n" + "\n".join(entries) + "\n"


def _drop_section(body: str, heading: str) -> str:
    """The body with one headed section (and its heading) taken out."""
    kept: list[str] = []
    dropping = False
    for line in body.replace("\r\n", "\n").splitlines():
        if line == heading:
            dropping = True
            continue
        if dropping and line.startswith("## "):
            dropping = False
        if not dropping:
            kept.append(line.rstrip())
    text = "\n".join(kept).rstrip()
    return f"{text}\n" if text else ""


def _replace_section(body: str, heading: str, lines: list[str]) -> str:
    """The body with one section's items replaced by ``lines``.

    The heading keeps its place, one blank line follows it, and the items
    stand on their own lines. A moved line that an earlier run already wrote
    is not in ``lines`` twice only: the caller rebuilds the whole section,
    so a stale moved line from a partial run is replaced, never duplicated.
    A body with no such heading gains it before ``## Expected files`` when
    there is one, else at the end.
    """
    text_lines = body.replace("\r\n", "\n").splitlines()
    start = next((i for i, line in enumerate(text_lines) if line.rstrip() == heading), None)
    section = [heading, "", *lines]
    if start is None:
        insert_at = next(
            (i for i, line in enumerate(text_lines) if line.rstrip() == "## Expected files"),
            len(text_lines),
        )
        merged = [*text_lines[:insert_at], *section, "", *text_lines[insert_at:]]
        return "\n".join(merged).rstrip() + "\n"
    end = start + 1
    while end < len(text_lines) and not text_lines[end].startswith("## "):
        end += 1
    merged = [*text_lines[:start], *section, "", *text_lines[end:]]
    return "\n".join(merged).rstrip() + "\n"


__all__ = ["criteria_numbers_text", "moved_line", "rewrite_after_split"]
