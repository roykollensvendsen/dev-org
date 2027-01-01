"""The marks that tell whether a view issue names the demo it follows (issue #3370).

The slice grammar and :mod:`dev_org.model.slices.view_demo` both read these marks, so
they stand below both. The owner's rule (issue #3245) is that a change to the
terminal view follows a demo he has tried first. An issue whose expected files
reach into the view's code and that adds something the reader sees (a screen,
a page, a key, a column) must carry a line
``Demo: <demo> - <view or screen in it>``. When no demo shows it, the line
says ``Demo: none``, and the issue must wait for a human. An issue that only
changes how a shown view reads its data adds nothing new to see and needs no
line.

This module imports nothing from dev-org: a change elsewhere can never reach
the readers of an issue body through it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The folder of the terminal view's code.
VIEW_FOLDER = "src/dev_org/entries/tui/"

#: The words shown when a view issue names no demo.
NO_DEMO_WORDS = "a view issue names no demo it follows"

#: The words shown when ``Demo: none`` is not held for a human.
DEMO_NONE_WORDS = "no demo shows it, so it needs needs:human and no ready"

_DEMO_LINE = re.compile(r"^\s*(?:[-*]\s*)?Demo:\s*(\S.*)$", re.MULTILINE | re.IGNORECASE)
_NONE = re.compile(r"^none\b", re.IGNORECASE)
_SURFACE = "screen|page|key|column|view|panel|pane|tab|grid|window|shortcut"
#: The key words a key press may name in any case (issue #4110).
#: Words that are also plain English after "press" ("press down on") are left
#: out; written with a capital they still count.
_KEY_WORDS = r"enter|esc|escape|tab|space|backspace|f\d{1,2}"
#: A pressed key: a name in capitals kept case-sensitive under IGNORECASE, or a
#: known key word, so "the keys they press unchanged" is no key press.
_KEY_PRESS = rf"\bpress(?:es|ing)?\s+[`'\"]?(?:(?-i:[A-Z])|(?:{_KEY_WORDS})\b)"
_NEW_SURFACE = re.compile(
    rf"\b(?:new|add|adds|added|another|extra)\s+(?:[\w-]+\s+){{0,2}}(?:{_SURFACE})s?\b"
    rf"|\bopen(?:s|ed)?\s+with\b|{_KEY_PRESS}",
    re.IGNORECASE,
)


def touches_view(files: Iterable[str]) -> bool:
    """Whether any expected file lies in the terminal view's code."""
    return any(path.strip("`").startswith(VIEW_FOLDER) for path in files)


def adds_surface(body: str) -> bool:
    """Whether the body asks for something new to see: a screen, key or column."""
    return _NEW_SURFACE.search(body) is not None


def demo_line(body: str) -> str | None:
    """The text after ``Demo:``, or None when the body has no such line."""
    match = _DEMO_LINE.search(body)
    return match.group(1).strip() if match else None


def demo_faults(body: str, files: Iterable[str], *, held: bool) -> dict[str, str]:
    """The ``no_demo`` fault a view issue earns, by code; empty when it is fine.

    ``held`` says whether the issue waits for a human, which a ``Demo: none``
    line requires. The caller reads that from the labels.
    """
    if not (touches_view(files) and adds_surface(body)):
        return {}
    line = demo_line(body)
    if line is None:
        return {"no_demo": NO_DEMO_WORDS}
    if _NONE.match(line) and not held:
        return {"no_demo": DEMO_NONE_WORDS}
    return {}


__all__ = [
    "DEMO_NONE_WORDS",
    "NO_DEMO_WORDS",
    "VIEW_FOLDER",
    "adds_surface",
    "demo_faults",
    "demo_line",
    "touches_view",
]
