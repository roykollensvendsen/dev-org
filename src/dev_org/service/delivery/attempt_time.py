"""The time a delivery's next attempt gets, read from the issue's past attempts (issue #1539).

An issue whose attempts keep running to the engine's time gets more time on
the next one (``limits.attempt_time_for``); the past durations come from the
trace, measured the way the flow diagnosis measures them.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.core.board.loop.limits import Limits, attempt_time_for
from dev_org.core.observe.flow.flow.diagnosis import DEFAULT_BUDGET_S, issue_durations

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from pathlib import Path

    TraceReader = Callable[[Path], Iterable[Mapping[str, object]]]


def for_issue(limits: Limits, trace: Path, external_id: str, *, read: TraceReader) -> int:
    """The attempt time for ``external_id``: the set time, or more once it keeps running out.

    The caller hands in ``read``, the trace reader, so this module needs no
    part of the follow package (issue #4998).
    """
    digits = re.sub(r"\D", "", external_id)
    if not digits:
        return limits.attempt_time_s
    durations = issue_durations(read(trace), int(digits))
    return attempt_time_for(limits, durations, judged_s=DEFAULT_BUDGET_S)


__all__ = ["for_issue"]
