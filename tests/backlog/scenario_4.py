"""The fault injected: a slice blocked by nothing but a missing ``ready``.

The whole point of ``ready`` is the operator's go (BOARD-R14, BOARD-R31): an
issue that is otherwise a clean slice -- right type, one priority, expected
files, no dependencies, no open PR -- must wait until the operator marks it
``ready``, and the loop must say so on the trail with the ready reason rather
than leave the wait silent. The stale-checkout night picked such an issue in
the absence of the guard. This scenario builds one slice that lacks only the
``ready`` label and asserts the loop starts nothing and skips it with the
ready label named.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from tests.backlog.runner import Trail

from tests.backlog.runner import build_backlog

NAME = "an issue missing only ready is skipped with the ready reason"

#: A slice body that follows the grammar, ready to be labelled ``ready``.
SLICE_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
    "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
)


def build(board_dir: Path) -> None:
    """Write one slice that lacks only the ``ready`` label onto the board."""
    build_backlog(
        [
            {
                "external_id": "4",
                "title": "ready to go but not labelled ready",
                "state": "Open",
                "labels": ["type:delivery", "prio:1"],
                "body": SLICE_BODY,
            }
        ],
        board_dir,
    )


def assert_trail(trail: Trail) -> None:
    """Assert nothing started and the wait was named with the ready reason."""
    assert trail.picked() == [], "without the ready label nothing may be started"
    assert trail.delivered() == []
    reason = trail.skip_reason("4")
    assert reason is not None, "the loop must name why the issue waited"
    assert "not labelled ready" in reason, f"the reason must name the ready gate: {reason}"
