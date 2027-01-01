"""The health report fitted to one screen of 80 by 24 (CLI-R48).

The watch reads ``dev-org health`` to see whether the lanes are stalled, so
the report has to stay on one screen however busy the board is. The drawing
part writes every row it knows; this part cuts the result to the screen:
lines no wider than 80 columns, and no more than 24 of them.

A report that is too long loses rows in this order: the blank lines between
sections, the lowest first; then the last rows of the longest section, so
every section keeps its heading row; then whole sections from the bottom.
Rows are left out whole, never cut, and one closing line counts them.
"""

from __future__ import annotations

import re

from dev_org.entries.cli import cli_view

#: The screen the whole report fits (CLI-R48): 24 rows of 80 columns.
SCREEN_ROWS = 24
SCREEN_COLUMNS = 80

#: A colour escape, which takes no column on the screen.
_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")


def fit_screen(lines: list[str], *, rows: int = SCREEN_ROWS, columns: int = SCREEN_COLUMNS) -> list[str]:
    """The report cut to ``rows`` lines of at most ``columns`` columns, whole rows only."""
    sections = _sections([_fit_width(line, columns) for line in lines])
    filled = sum(len(section) for section in sections)
    if filled > rows:
        left_out = _trim(sections, rows - 1)
        return [*_joined(sections, blanks=0), f"... and {left_out} more row(s) left out"]
    return _joined(sections, blanks=rows - filled)


def _sections(lines: list[str]) -> list[list[str]]:
    """The report's sections: runs of lines between blank lines, none empty."""
    sections: list[list[str]] = [[]]
    for line in lines:
        if line.strip():
            sections[-1].append(line)
        elif sections[-1]:
            sections.append([])
    return [section for section in sections if section]


def _joined(sections: list[list[str]], *, blanks: int) -> list[str]:
    """The sections as lines, with a blank line between the first ``blanks`` pairs of them."""
    lines: list[str] = []
    for index, section in enumerate(sections):
        if index and index <= blanks:
            lines.append("")
        lines.extend(section)
    return lines


def _trim(sections: list[list[str]], room: int) -> int:
    """Leave rows out of ``sections`` in place until they fill ``room`` lines; the count left out.

    The longest section with more than its heading loses its last row first;
    when every section is down to its heading, the lowest section goes whole.
    """
    left_out = 0
    while sum(len(section) for section in sections) > room:
        longest = max(sections, key=len)
        if len(longest) > 1:
            longest.pop()
            left_out += 1
        else:
            left_out += len(sections.pop())
    return left_out


def _fit_width(line: str, columns: int) -> str:
    """One line no wider than the screen; a cut line loses its colour, never a column too many."""
    plain = _ESCAPE.sub("", line)
    if cli_view.display_width(plain) <= columns:
        return line
    return cli_view.cut(plain, columns, ascii_marks=True)
