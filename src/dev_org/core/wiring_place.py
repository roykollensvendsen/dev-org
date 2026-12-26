"""Where a new wiring file may stand, read from an issue's expected files (issue #3766).

Wiring is the code that picks which adapter a step runs with. Since PR #3752
no command file may import an adapter, so a new wiring file under the
commands folder can never pass CI. Issue #3692 still asked for one, following
an older wiring file there, and two attempts failed on it. The slice grammar
reads this rule so ``dev-org issue-check`` refuses such an issue before an
attempt is spent; the groomer's rules in the backlog skill say the same.

The wiring files that stood under the commands folder when this rule came are
named below; an issue may still change them, and that list may only shrink.

This module imports nothing from dev-org.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The commands folder, where a new wiring file may not stand.
COMMANDS_FOLDER = "src/dev_org/commands/"

#: The folder that holds wiring which picks adapters.
WIRING_FOLDER = "src/dev_org/loop_wiring/"

#: The words shown when an issue names a new wiring file under the commands.
WIRING_WORDS = (
    "a new wiring file under src/dev_org/commands/ may not import an adapter; "
    "wiring which picks adapters belongs in src/dev_org/loop_wiring/"
)

#: The wiring files already under the commands folder (issue #3766); only shrinks.
EXISTING_COMMAND_WIRING = frozenset(
    {
        "diagnosis_wiring.py",
        "engine_lanes_wiring.py",
        "iteration_wiring.py",
        "merge_step_wiring.py",
        "message_wiring.py",
        "node_work_wiring.py",
        "refill_wiring.py",
        "repeat_wiring.py",
        "retry_wiring.py",
        "shared_failure_wiring.py",
        "stop_issue_wiring.py",
    }
)


def misplaced_wiring(path: str) -> bool:
    """Whether one expected file is a new wiring file under the commands folder."""
    if not path.startswith(COMMANDS_FOLDER):
        return False
    name = path.removeprefix(COMMANDS_FOLDER)
    return "wiring" in name and name not in EXISTING_COMMAND_WIRING


def wiring_faults(files: Iterable[str]) -> dict[str, str]:
    """The ``misplaced_wiring`` fault an issue earns, by code; empty when it is fine."""
    if any(misplaced_wiring(path) for path in files):
        return {"misplaced_wiring": WIRING_WORDS}
    return {}


__all__ = [
    "COMMANDS_FOLDER",
    "EXISTING_COMMAND_WIRING",
    "WIRING_FOLDER",
    "WIRING_WORDS",
    "misplaced_wiring",
    "wiring_faults",
]
