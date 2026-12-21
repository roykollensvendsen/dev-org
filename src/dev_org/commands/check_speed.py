"""Which run of ``dev-org check`` leaves the speed tests out (issue #2294).

A test marked ``speed`` checks a wall-clock limit. On the delivery machine,
four lanes at once push the load to 15 to 25, so such a limit measured the
load and failed nearly every delivery's local run. The local check leaves
them out and says how many; CI, which sets ``CI``, still runs them all
before a merge.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: pytest's selection that drops the speed tests.
LEAVE_OUT = '-m "not speed"'

_DESELECTED = re.compile(r"(\d+) deselected")


def on_ci(env: Mapping[str, str]) -> bool:
    """Whether the check runs on CI, which sets ``CI`` to a true value."""
    return env.get("CI", "").strip().lower() in {"1", "true", "yes"}


def speed_selection(env: Mapping[str, str]) -> str:
    """The pytest selection for this run: all tests on CI, no speed tests elsewhere."""
    return "" if on_ci(env) else LEAVE_OUT


def left_out_note(gate: str, stdout: str) -> str:
    """The line that says how many speed tests a passed gate left out, or nothing."""
    if LEAVE_OUT not in gate:
        return ""
    found = _DESELECTED.findall(stdout)
    count = int(found[-1]) if found else 0
    return f"Left out {count} speed tests (wall-clock limits); CI runs them before merge."
