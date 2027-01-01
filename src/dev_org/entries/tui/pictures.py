"""Pictures of the view that place every number by its own position (issue #3113).

Rich writes one run of text for each stretch of one style. A plain number and
the blanks before it are one run, placed where the blanks start; a coloured
number is a run of its own. Some programs that show a picture, ``rsvg-convert``
among them, drop the blanks a run starts with. Plain numbers then slid to the
left edge of their column while coloured ones stayed right.
"""

from __future__ import annotations

import html
import re

#: A run that starts with blanks: up to its place, the place, up to its length, the length,
#: the rest of the tag, the blanks, and the text after them.
_BLANK_FIRST = re.compile(
    r'(<text [^>]*?\bx=")([\d.]+)("[^>]*? textLength=")([\d.]+)("[^>]*>)((?:&#160;)+)([^<]+)</text>'
)


def _split(run: re.Match[str]) -> str:
    start, x, middle, length, end, blanks, text = run.groups()
    count = len(html.unescape(blanks))
    cell = float(length) / (count + len(html.unescape(text)))
    led = count * cell
    return (
        f"{start}{x}{middle}{led:g}{end}{blanks}</text>"
        f"{start}{float(x) + led:g}{middle}{float(length) - led:g}{end}{text}</text>"
    )


def anchored(svg: str) -> str:
    """The picture with the blanks before a text in a run of their own; its text stays the same."""
    return _BLANK_FIRST.sub(_split, svg)
