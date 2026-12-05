"""Slice parser: read and rewrite one issue body in the BOARD-R4 grammar.

One parser must read every issue body (BOARD-R4): the epic line and the
short-name line at the top, then the headed sections a slice carries. This
module is that reader for the parts a split needs -- the criteria word for
word, the expected files, and the dependencies -- plus the two rewrites a
carried-out split performs on the old issue: replacing its criteria and
appending the ``## Split into`` list. It is pure text work with no board or
adapter knowledge, so a test double and the live board read alike.

The grammar follows BOARD-R4 where a split depends on it: CRLF becomes LF,
trailing spaces drop, blank lines and HTML comment lines are ignored, a
section starts at a line that is exactly ``## <Name>``, a criterion is
``- [ ] <text>`` ( ``- [x]`` and ``- [X]`` are ticked) with a two-space
continuation joining its text, a file item is ``- <path>`` (the path may sit
in backticks), and a dependency is ``- #<number>`` followed by words for
people, or the single ``- nothing``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

EPIC_LINE = re.compile(r"^Part of epic #(\d+)$")
SHORT_NAME_LINE = re.compile(r"^Short name: (.+)$")
CRITERION_ITEM = re.compile(r"^- \[([ xX])\] (.+)$")
DEPENDS_ITEM = re.compile(r"^- #(\d+)(?: .*)?$")

#: The heading a carried-out umbrella split appends to the old issue.
SPLIT_INTO_HEADING = "## Split into"

#: A moved-criteria line a split writes under the kept criteria (BOARD-R30).
MOVED_LINE = re.compile(r"^Criteria .+ moved to #(\d+)\.$")

ACCEPTANCE_HEADING = "## Acceptance criteria"


@dataclass(frozen=True)
class Criterion:
    """One acceptance criterion: its number in body order, ticked, and text."""

    n: int
    ticked: bool
    text: str


@dataclass(frozen=True)
class SliceForm:
    """What the parser reads from one issue body."""

    epic: int | None
    short_name: str | None
    criteria: tuple[Criterion, ...]
    expected_files: tuple[str, ...]
    depends_on: tuple[int, ...]


def _significant_lines(body: str) -> list[str]:
    """The body's lines with CRLF folded, trailing spaces dropped, blanks gone."""
    folded = body.replace("\r\n", "\n")
    return [line.rstrip() for line in folded.splitlines() if line.strip() and not _is_comment(line)]


def _is_comment(line: str) -> bool:
    """Whether a line is a whole-line HTML comment, which the grammar ignores."""
    return line.lstrip().startswith("<!--")


def _sections(lines: list[str]) -> dict[str, list[str]]:
    """Section lines by heading, text before the first heading under ``""``."""
    sections: dict[str, list[str]] = {"": []}
    heading = ""
    for line in lines:
        if line.startswith("## "):
            heading = line
            sections.setdefault(heading, [])
        else:
            sections[heading].append(line)
    return sections


def parse_slice(body: str) -> SliceForm:
    """Read one issue body as BOARD-R4 reads it (the parts a split needs)."""
    lines = _significant_lines(body)
    epic: int | None = None
    short_name: str | None = None
    top = _sections(lines)[""]
    index = 0
    if top:
        match = EPIC_LINE.match(top[0])
        if match:
            epic = int(match.group(1))
            index = 1
    if index < len(top):
        match = SHORT_NAME_LINE.match(top[index])
        if match:
            short_name = match.group(1).strip()
    sections = _sections(lines)
    return SliceForm(
        epic=epic,
        short_name=short_name,
        criteria=_criteria(sections.get(ACCEPTANCE_HEADING, [])),
        expected_files=_files(sections.get("## Expected files", [])),
        depends_on=_depends(sections.get("## Depends on", [])),
    )


def _criteria(lines: list[str]) -> tuple[Criterion, ...]:
    """The criteria of one section, numbered from 1 in body order."""
    criteria: list[Criterion] = []
    for line in lines:
        match = CRITERION_ITEM.match(line)
        if match:
            criteria.append(
                Criterion(
                    n=len(criteria) + 1,
                    ticked=match.group(1) in {"x", "X"},
                    text=match.group(2).strip(),
                )
            )
        elif line.startswith("  ") and criteria:
            last = criteria[-1]
            criteria[-1] = Criterion(n=last.n, ticked=last.ticked, text=f"{last.text} {line.strip()}")
    return tuple(criteria)


def _files(lines: list[str]) -> tuple[str, ...]:
    """The expected files of one section, backticks removed, order kept."""
    files: list[str] = []
    for line in lines:
        if not line.startswith("- "):
            continue
        name = line[2:].strip().strip("`")
        if name and name not in files:
            files.append(name)
    return tuple(files)


def _depends(lines: list[str]) -> tuple[int, ...]:
    """The dependency numbers of one section; ``- nothing`` reads as none."""
    depends: list[int] = []
    for line in lines:
        match = DEPENDS_ITEM.match(line)
        if match:
            depends.append(int(match.group(1)))
    return tuple(depends)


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


__all__ = [
    "ACCEPTANCE_HEADING",
    "SPLIT_INTO_HEADING",
    "Criterion",
    "SliceForm",
    "criteria_numbers_text",
    "moved_line",
    "parse_slice",
    "rewrite_after_split",
]
