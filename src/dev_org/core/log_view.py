"""The printed log page, kept at its old address (issue #1540).

The page now lives in :mod:`dev_org.core.views.log_view`, and an issue's
state in :mod:`dev_org.core.views.issue_state`. This module re-exports
their names so no caller has to change.
"""

from __future__ import annotations

from dev_org.core.views.issue_state import (
    MARKS,
    NOT_A_SIGN_OF_LIFE,
    alarm,
    issue_mark,
    issue_state,
    local_time,
    needs_you_count,
)
from dev_org.core.views.log_view import (
    GAP,
    NARROW_WIDTH,
    STANDARD_WIDTH,
    TIME_WIDTH,
    VIEW_LIMIT,
    WORD_COLOURS,
    WORD_WIDTH,
    day_line,
    event_lines,
    first_line,
    fold,
    fold_key,
    issue_width,
    live_line,
    render,
    selection,
)

__all__ = [
    "GAP",
    "MARKS",
    "NARROW_WIDTH",
    "NOT_A_SIGN_OF_LIFE",
    "STANDARD_WIDTH",
    "TIME_WIDTH",
    "VIEW_LIMIT",
    "WORD_COLOURS",
    "WORD_WIDTH",
    "alarm",
    "day_line",
    "event_lines",
    "first_line",
    "fold",
    "fold_key",
    "issue_mark",
    "issue_state",
    "issue_width",
    "live_line",
    "local_time",
    "needs_you_count",
    "render",
    "selection",
]
