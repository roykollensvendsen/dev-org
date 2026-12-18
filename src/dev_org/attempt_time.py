"""The time a delivery's next attempt gets, read from the issue's past attempts (issue #1539).

An issue whose attempts keep running to the engine's time gets more time on
the next one (``limits.attempt_time_for``); the past durations come from the
trace, measured the way the flow diagnosis measures them.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.commands.diagnose import read_trace
from dev_org.core.flow_diagnosis import DEFAULT_BUDGET_S, issue_durations
from dev_org.core.limits import Limits, attempt_time_for

if TYPE_CHECKING:
    from pathlib import Path


def for_issue(limits: Limits, trace: Path, external_id: str) -> int:
    """The attempt time for ``external_id``: the set time, or more once it keeps running out."""
    digits = re.sub(r"\D", "", external_id)
    if not digits:
        return limits.attempt_time_s
    durations = issue_durations(read_trace(trace), int(digits))
    return attempt_time_for(limits, durations, judged_s=DEFAULT_BUDGET_S)


__all__ = ["for_issue"]
