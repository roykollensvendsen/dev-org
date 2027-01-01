"""The colour of a state in the tmux views: its mark and its word, nothing else (TMUX-R9).

Every window takes a state's colour from :data:`STATE_COLOURS`, so a state
reads the same in the status line, the overview and a delivery window. The
colours are the log page's own (LOG-R14): a state borrows the colour of the
log word that brings it about, ``running`` the blue of ``started``. Colour
only adds; the caller decides whether it is on (``NO_COLOR``), and a row
drawn without it is the same text.
"""

from __future__ import annotations

import re

from dev_org.core.observe.views.views.issue_state import MARKS
from dev_org.core.observe.views.views.log_view import WORD_COLOURS

#: The log word whose colour each state takes (LOG-R14). ``waiting`` and
#: ``ready`` have none: nothing in them asks to be seen.
_STATE_WORDS: dict[str, str] = {
    "done": "merged",
    "running": "started",
    "checking": "PR opened",
    "quiet": "QUIET",
    "partial": "PARTIAL",
    "needs you": "NEEDS YOU",
    "failed": "FAILED",
}

#: Each coloured state's 8-colour code, the one table every window reads.
STATE_COLOURS: dict[str, str] = {state: WORD_COLOURS[word] for state, word in _STATE_WORDS.items()}

#: The tmux style name of each 8-colour code, for the status line.
TMUX_COLOUR_NAMES: dict[str, str] = {
    "31": "red",
    "32": "green",
    "33": "yellow",
    "34": "blue",
    "36": "cyan",
}

#: Every mark, UTF-8 and ASCII, to the state it stands for. ``?`` is both.
MARK_STATES: dict[str, str] = {mark: state for state, pair in MARKS.items() for mark in pair}

_MARK_ROW = re.compile(r"(?P<mark>\S) (?P<issue>#\d+)(?P<rest>.*)", re.DOTALL)


def _paint(text: str, state: str) -> str:
    """``text`` in the terminal colour of ``state``, or as it is when the state has none."""
    code = STATE_COLOURS.get(state)
    return f"\033[{code}m{text}\033[0m" if code else text


def paint_row(row: str) -> str:
    """A pane row with its leading mark and its state word in the state's colour.

    A row that starts ``<mark> #<issue>`` names a state: the mark takes its
    colour, and so does the state word when the mark's own word follows the
    issue (``● #13 running``). A title after the issue stays plain, and a row
    that does not start with a mark is returned unchanged.
    """
    found = _MARK_ROW.fullmatch(row)
    state = MARK_STATES.get(found["mark"]) if found else None
    if found is None or state is None:
        return row
    rest = found["rest"]
    word = f" {state}"
    if rest == word or rest.startswith(f"{word} "):
        rest = f" {_paint(state, state)}{rest[len(word) :]}"
    return f"{_paint(found['mark'], state)} {found['issue']}{rest}"


def paint_status_mark(mark: str) -> str:
    """A status-line mark in its state's colour, as a tmux style (TMUX-R5, TMUX-R9)."""
    code = STATE_COLOURS.get(MARK_STATES.get(mark, ""))
    return f"#[fg={TMUX_COLOUR_NAMES[code]}]{mark}#[default]" if code else mark


__all__ = [
    "MARK_STATES",
    "STATE_COLOURS",
    "TMUX_COLOUR_NAMES",
    "paint_row",
    "paint_status_mark",
]
